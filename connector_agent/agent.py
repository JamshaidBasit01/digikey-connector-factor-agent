"""The manufacturer price-factor agent.

For every category x pin count it:
  1. searches each manufacturer's parts and keeps eligible ones (active, right pin count, right category);
  2. picks the baseline (anchor) part that yields the best comparable coverage;
  3. scores every comparison candidate against it and rejects must-match conflicts;
  4. selects the highest-confidence match per manufacturer and lists close alternatives;
  5. selects prices at the break closest to the target quantity and computes the factor;
then summarizes factors per manufacturer and category.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

from .categories import CATEGORIES, CategoryDef
from .digikey import DigiKeyAuthError, DigiKeyBudgetError, DigiKeyError
from .matching import compare_parts
from .models import CONFIDENCE_RANK, Confidence, MatchResult, Part, PriceSelection, Status, Tier
from .pricing import select_price
from .sources import DataSource, match_manufacturers
from .stats import FactorSummary, Trend, exploratory_trend, summarize

FLAG_STATUSES = ("not for new designs", "last time buy")
EXCLUDE_STATUSES = ("obsolete", "discontinued")


@dataclass
class RunConfig:
    baseline: str = "TE Connectivity"
    comparisons: list[str] = field(default_factory=lambda: ["Molex", "Hirschmann", "Lear"])
    categories: list[str] = field(default_factory=lambda: list(CATEGORIES))
    pins: list[int] = field(default_factory=lambda: [2, 3, 4, 5])
    target_qty: int = 2500
    min_confidence: Confidence = Confidence.MEDIUM  # minimum confidence included in averages
    max_results_per_search: int = 100
    max_anchor_candidates: int = 25
    alternative_window: float = 3.0  # score points from the best that count as "similar"


@dataclass
class Candidate:
    part: Part
    match: MatchResult
    price: Optional[PriceSelection]
    price_reason: str


@dataclass
class TraceEvent:
    time: str
    level: str
    step: str
    message: str


@dataclass
class PairResult:
    category: str
    category_label: str
    pins: int
    manufacturer: str
    baseline: Optional[Part]
    baseline_price: Optional[PriceSelection]
    baseline_price_reason: str
    baseline_reason: str
    comparison: Optional[Part] = None
    match: Optional[MatchResult] = None
    comparison_price: Optional[PriceSelection] = None
    comparison_price_reason: str = ""
    factor: Optional[float] = None
    included: bool = False
    reason: str = ""
    flags: list[str] = field(default_factory=list)
    selection_reason: str = ""
    alternatives: list[Candidate] = field(default_factory=list)
    candidates_found: int = 0
    candidates_eligible: int = 0
    candidates_accepted: int = 0
    rejection_reasons: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class ManufacturerSummary:
    category: str
    category_label: str
    baseline: str
    manufacturer: str
    factors_by_pin: dict[int, float]
    excluded: dict[int, str]
    summary: FactorSummary
    trend: Optional[Trend]
    trend_note: str


@dataclass
class RunResult:
    config: RunConfig
    source_description: str
    origin: str
    currency: str
    started_at: str
    finished_at: str = ""
    pairs: list[PairResult] = field(default_factory=list)
    summaries: list[ManufacturerSummary] = field(default_factory=list)
    trace: list[TraceEvent] = field(default_factory=list)
    resolved_manufacturers: dict[str, list[str]] = field(default_factory=dict)
    # every eligible part evaluated: (category key, pins, role, manufacturer label, part) for analytics
    catalog: list[tuple[str, int, str, str, Part]] = field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_price(p: Optional[PriceSelection]) -> int:
    return 1 if p is not None else 0


def _break_distance(p: Optional[PriceSelection], target: int) -> float:
    """Relative distance of the selected break from the target (0 = exact); inf when unpriced."""
    return abs(p.quantity - target) / target if p else float("inf")


FAR_BREAK_RATIO = 2.0  # flag a selected break more than 2x away from the target quantity


def _cand_key(c: Candidate, target: int = 2500):
    """Ascending sort key: best candidate first. Price level is never used, so selection
    cannot bias the factor toward cheaper or dearer parts; only how close the listed
    break is to the target quantity breaks ties."""
    return (
        -CONFIDENCE_RANK[c.match.confidence],
        -c.match.score_pct,
        -_has_price(c.price),
        round(_break_distance(c.price, target), 3),
        c.match.counts["unknown"],
        -c.part.completeness,
        c.part.mpn,  # deterministic final tie-break
    )


class ConnectorFactorAgent:
    def __init__(self, source: DataSource, progress: Optional[Callable[[float, str], None]] = None,
                 datasheets=None):
        self.source = source
        self.datasheets = datasheets  # optional DatasheetReader
        self.progress = progress or (lambda f, m: None)
        self.result: Optional[RunResult] = None

    # ------------------------------------------------------------------ logging
    def log(self, level: str, step: str, message: str):
        if self.result is not None:
            self.result.trace.append(TraceEvent(_now(), level, step, message))

    # ------------------------------------------------------------------ helpers
    def _resolve(self, name: str) -> list[dict]:
        hits = match_manufacturers(name, self.source.manufacturers())
        self.result.resolved_manufacturers[name] = [h["Name"] for h in hits]
        if hits:
            self.log("info", "Resolve manufacturer",
                     f'"{name}" → {len(hits)} Digi-Key manufacturer entr{"y" if len(hits) == 1 else "ies"}: '
                     + ", ".join(h["Name"] for h in hits))
        else:
            self.log("warn", "Resolve manufacturer", f'"{name}" is not listed as a manufacturer on Digi-Key')
        return hits

    def _eligible(self, parts: list[Part], cat: CategoryDef, pins: int, ids: set[str], who: str):
        keep: list[Part] = []
        reasons: Counter = Counter()
        for p in parts:
            st = p.status.lower()
            pos = p.value("positions")
            if p.manufacturer_id not in ids:
                reasons["different manufacturer"] += 1
            elif not p.in_scope:
                reasons["not a connector body" if "accessory" in p.scope_reason else "out-of-scope category"] += 1
            elif any(s in st for s in EXCLUDE_STATUSES):
                reasons[f"status {p.status}"] += 1
            elif pos is None:
                reasons["position count not listed"] += 1
            elif pos != pins:
                reasons["different position count"] += 1
            else:
                member, why = cat.membership(p)
                if member is None:
                    reasons[f"category unclear ({why})"] += 1
                elif not member:
                    reasons["outside category"] += 1
                else:
                    keep.append(p)
        detail = "; ".join(f"{k}: {v}" for k, v in reasons.most_common(4))
        self.log("info", "Filter candidates",
                 f"{who}: {len(parts)} found → {len(keep)} eligible" + (f" (excluded — {detail})" if detail else ""))
        return keep

    def _candidates(self, base: Part, comps: list[Part], cat_key: str) -> tuple[list[Candidate], Counter]:
        accepted: list[Candidate] = []
        rejected: Counter = Counter()
        for c in comps:
            mr = compare_parts(base, c, cat_key)
            if mr.rejected:
                for f in mr.fields:
                    if f.tier == Tier.MUST and f.status == Status.CONFLICT:
                        rejected[f.label] += 1
                continue
            price, why = select_price(c.price_breaks, self.result.config.target_qty, c.currency)
            accepted.append(Candidate(c, mr, price, why))
        accepted.sort(key=lambda c: _cand_key(c, self.result.config.target_qty))
        return accepted, rejected

    # ------------------------------------------------------------------ main
    def run(self, cfg: RunConfig) -> RunResult:
        self.result = RunResult(cfg, self.source.description, self.source.origin, self.source.currency, _now())
        self.log("info", "Start",
                 f"Baseline {cfg.baseline} vs {', '.join(cfg.comparisons)}; categories "
                 f"{', '.join(CATEGORIES[c].label for c in cfg.categories)}; pins {cfg.pins}; "
                 f"target quantity {cfg.target_qty:,}; source: {self.source.description}")

        # Normalize inputs: unique comparison names (case-insensitive), valid categories and pin counts.
        seen_names: set[str] = set()
        names: list[str] = []
        for n in cfg.comparisons:
            n = (n or "").strip()
            if n and n.lower() not in seen_names and n.lower() != cfg.baseline.strip().lower():
                seen_names.add(n.lower())
                names.append(n)
            elif n:
                self.log("warn", "Inputs", f'Ignored comparison "{n}" (duplicate or same as baseline)')
        cfg.comparisons = names
        cfg.categories = [c for c in dict.fromkeys(cfg.categories) if c in CATEGORIES]
        cfg.pins = sorted({int(p) for p in cfg.pins if int(p) > 0})

        base_ids = {str(m["Id"]) for m in self._resolve(cfg.baseline)}
        comp_ids: dict[str, set[str]] = {}
        self._same_as_baseline: set[str] = set()
        for name in cfg.comparisons:
            ids = {str(m["Id"]) for m in self._resolve(name)}
            overlap = ids & base_ids
            if overlap and overlap == ids:
                self._same_as_baseline.add(name)
            if overlap:
                self.log("warn", "Resolve manufacturer",
                         f'"{name}" shares {len(overlap)} Digi-Key manufacturer entr{"y" if len(overlap) == 1 else "ies"} '
                         f"with the baseline; those entries are excluded so the baseline is never compared with itself")
                ids -= overlap
            comp_ids[name] = ids

        total_steps = max(1, len(cfg.categories) * len(cfg.pins))
        step = 0
        budget_hit: Optional[str] = None
        for cat_key in cfg.categories:
            cat = CATEGORIES[cat_key]
            for pins in cfg.pins:
                step += 1
                self.progress(step / total_steps, f"{cat.label} · {pins} positions")
                if budget_hit:
                    self._fail_cell(cat, pins, comp_ids, f"Not run: {budget_hit}")
                    continue
                try:
                    self._run_cell(cfg, cat, pins, base_ids, comp_ids)
                except DigiKeyAuthError:
                    raise
                except DigiKeyBudgetError as e:
                    budget_hit = str(e)
                    self.log("error", f"{cat.label} · {pins} pos", budget_hit)
                    self._fail_cell(cat, pins, comp_ids, f"Not run: {budget_hit}")
                except DigiKeyError as e:
                    self.log("error", f"{cat.label} · {pins} pos", f"Data retrieval failed: {e}")
                    self._fail_cell(cat, pins, comp_ids, f"Data retrieval failed: {e}")

        self._summarize(cfg)
        self.result.finished_at = _now()
        self.log("info", "Done", f"{sum(p.included for p in self.result.pairs)} valid factors "
                                 f"from {len(self.result.pairs)} comparisons")
        return self.result

    def _fail_cell(self, cat: CategoryDef, pins: int, comp_ids, reason: str):
        """Record a cell that could not be evaluated; drop any partial rows already added for it."""
        self.result.pairs = [p for p in self.result.pairs if not (p.category == cat.key and p.pins == pins)]
        for name in comp_ids:
            self.result.pairs.append(PairResult(cat.key, cat.label, pins, name, None, None, "", "", reason=reason))

    def _run_cell(self, cfg: RunConfig, cat: CategoryDef, pins: int, base_ids, comp_ids):
        cell = f"{cat.label} · {pins} pos"
        n = cfg.max_results_per_search

        base_parts: list[Part] = []
        if base_ids:
            found = self.source.search(cat, pins, sorted(base_ids), n, lambda lv, m: self.log(lv, cell, m))
            base_parts = self._eligible(found, cat, pins, base_ids, f"{cell} · {cfg.baseline}")
            self.result.catalog.extend((cat.key, pins, "baseline", cfg.baseline, p) for p in base_parts)
        comp_parts: dict[str, list[Part]] = {}
        comp_found: dict[str, int] = {}
        for name, ids in comp_ids.items():
            if not ids:
                comp_parts[name], comp_found[name] = [], 0
                continue
            found = self.source.search(cat, pins, sorted(ids), n, lambda lv, m: self.log(lv, cell, m))
            comp_found[name] = len(found)
            comp_parts[name] = self._eligible(found, cat, pins, ids, f"{cell} · {name}")
            self.result.catalog.extend((cat.key, pins, "comparison", name, p) for p in comp_parts[name])

        def blank(name: str, reason: str, base=None, bprice=None, bwhy="", breason=""):
            self.result.pairs.append(PairResult(cat.key, cat.label, pins, name, base, bprice, bwhy, breason,
                                                reason=reason, candidates_found=comp_found.get(name, 0),
                                                candidates_eligible=len(comp_parts.get(name, []))))

        if not base_parts:
            why = ("Baseline manufacturer not found on Digi-Key" if not base_ids
                   else f"No eligible {cfg.baseline} part for this category and pin count")
            self.log("warn", cell, why)
            for name in comp_ids:
                blank(name, why)
            return

        # ---- choose the baseline anchor
        priced = {id(b): select_price(b.price_breaks, cfg.target_qty, b.currency) for b in base_parts}
        pool = sorted(base_parts, key=lambda b: (-_has_price(priced[id(b)][0]), -b.completeness, b.mpn))
        pool = pool[: cfg.max_anchor_candidates]
        best_anchor, best_key, best_sets, coverage, best_n = None, None, None, 0, 0
        for b in pool:
            sets = {name: self._candidates(b, comps, cat.key) for name, comps in comp_parts.items()}
            tops = [acc[0] for acc, _ in sets.values() if acc]
            n_priced = sum(1 for t in tops if t.price is not None)
            n_comparable = sum(len(acc) for acc, _ in sets.values())
            key = (  # ascending: smaller is better
                -_has_price(priced[id(b)][0]),
                -n_priced,
                -sum(CONFIDENCE_RANK[t.match.confidence] for t in tops),
                # A baseline part with more comparable alternatives is more representative of the
                # market and less sensitive to one unusual match, so it ranks before raw score.
                -n_comparable,
                -round(sum(t.match.score_pct for t in tops), 1),
                -b.completeness,
                b.mpn,
            )
            if best_key is None or key < best_key:
                best_anchor, best_key, best_sets, coverage, best_n = b, key, sets, n_priced, n_comparable
        base = best_anchor
        bprice, bwhy = priced[id(base)]
        breason = (
            f"Selected from {len(base_parts)} eligible {cfg.baseline} part(s) ({len(pool)} evaluated): "
            f"gives priced comparable matches for {coverage} of {len(comp_parts)} manufacturer(s) "
            f"with the highest combined confidence and the most comparable alternatives ({best_n}); "
            f"{'has' if bprice else 'no'} usable price"
        )
        self.log("info", cell, f"Baseline anchor {base.mpn} — {breason}")

        # ---- per manufacturer selection
        for name, comps in comp_parts.items():
            if not comp_ids[name]:
                why = ("Same Digi-Key manufacturer as the baseline; not compared with itself"
                       if name in self._same_as_baseline else "Manufacturer not found on Digi-Key")
                blank(name, why, base, bprice, bwhy, breason)
                continue
            accepted, rejected = best_sets[name]
            pr = PairResult(cat.key, cat.label, pins, name, base, bprice, bwhy, breason,
                            candidates_found=comp_found[name], candidates_eligible=len(comps),
                            candidates_accepted=len(accepted), rejection_reasons=rejected.most_common(5))
            self.result.pairs.append(pr)
            if not comps:
                pr.reason = f"No eligible {name} part on Digi-Key for this category and pin count"
                self.log("warn", cell, f"{name}: {pr.reason}")
                continue
            if not accepted:
                top = ", ".join(f"{k} ({v})" for k, v in rejected.most_common(3))
                pr.reason = f"No comparable part: all {len(comps)} eligible candidate(s) conflict on must-match fields — {top}"
                self.log("warn", cell, f"{name}: {pr.reason}")
                continue

            best = accepted[0]
            pr.comparison, pr.match = best.part, best.match
            pr.comparison_price, pr.comparison_price_reason = best.price, best.price_reason
            similar = [c for c in accepted[1:]
                       if c.match.confidence == best.match.confidence
                       and c.match.score_pct >= best.match.score_pct - cfg.alternative_window]
            pr.alternatives = similar[:3]
            if self.datasheets is not None:  # datasheet evidence for the selected pair, then re-score
                notes = self.datasheets.enrich(base) + self.datasheets.enrich(best.part)
                if notes:
                    pr.match = compare_parts(base, best.part, cat.key)
                    self.log("info", cell, f"{name}: datasheet evidence added ({'; '.join(notes)}); "
                                           f"re-scored {pr.match.score_pct:.0f}% {pr.match.confidence.value}")
                    if pr.match.rejected:
                        pr.reason = "Rejected after datasheet review: " + "; ".join(pr.match.rejection_reasons)
                        self.log("warn", cell, f"{name}: {pr.reason}")
                        continue
            pr.selection_reason = self._explain_selection(best, accepted, similar)
            self.log("info", cell, f"{name}: selected {best.part.mpn} — {pr.selection_reason}")
            self._price_and_factor(cfg, pr)

    @staticmethod
    def _explain_selection(best: Candidate, accepted: list[Candidate], similar: list[Candidate]) -> str:
        m = best.match
        text = (f"Highest-ranked of {len(accepted)} accepted candidate(s): {m.confidence.value} confidence, "
                f"{m.score_pct:.0f}% weighted match ({m.counts['match']} match, {m.counts['partial']} partial, "
                f"{m.counts['conflict']} conflict, {m.counts['unknown']} unknown)")
        if similar:
            alt = ", ".join(f"{c.part.mpn} ({c.match.score_pct:.0f}%)" for c in similar[:3])
            text += (f". Similar alternatives: {alt}; ranked by confidence, then score, then price availability, "
                     "then fewer unknowns and listing completeness")
        return text

    def _price_and_factor(self, cfg: RunConfig, pr: PairResult):
        m = pr.match
        flags = pr.flags
        if m.confidence == Confidence.LOW:
            flags.append("LOW-CONFIDENCE match")
        must_unknown = [f.label for f in m.fields if f.tier == Tier.MUST and f.status == Status.UNKNOWN]
        if must_unknown:
            flags.append("Unknown must-match: " + ", ".join(must_unknown))
        for part, who in ((pr.baseline, "Baseline"), (pr.comparison, "Comparison")):
            if any(s in part.status.lower() for s in FLAG_STATUSES):
                flags.append(f"{who} status: {part.status}")
        if self.result.origin == "synthetic":
            flags.append("SYNTHETIC demo data")

        bp, cp = pr.baseline_price, pr.comparison_price
        if bp is None:
            pr.reason = f"Baseline {pr.baseline_price_reason}"
            return
        if cp is None:
            pr.reason = f"Comparison {pr.comparison_price_reason}"
            return
        if bp.currency != cp.currency:
            pr.reason = f"Currency mismatch ({bp.currency} vs {cp.currency}); no conversion applied"
            return
        if bp.tie:
            flags.append("Baseline price-break tie (lower qty used)")
        if cp.tie:
            flags.append("Comparison price-break tie (lower qty used)")
        if bp.quantity != cp.quantity:
            flags.append(f"Different selected breaks ({bp.quantity:,} vs {cp.quantity:,})")
        for who, sel in (("Baseline", bp), ("Comparison", cp)):
            ratio = max(sel.quantity, cfg.target_qty) / max(1, min(sel.quantity, cfg.target_qty))
            if ratio > FAR_BREAK_RATIO:
                flags.append(f"{who} break far from target ({sel.quantity:,} vs {cfg.target_qty:,}): "
                             "only listed break(s) used, price may not reflect target volume")
        pr.factor = cp.unit_price / bp.unit_price
        if CONFIDENCE_RANK[m.confidence] >= CONFIDENCE_RANK[cfg.min_confidence]:
            pr.included = True
        else:
            pr.reason = (f"Factor shown but excluded from averages: {m.confidence.value} confidence "
                         f"(minimum {cfg.min_confidence.value})")

    def _summarize(self, cfg: RunConfig):
        for cat_key in cfg.categories:
            for name in cfg.comparisons:
                rows = [p for p in self.result.pairs if p.category == cat_key and p.manufacturer == name]
                by_pin = {p.pins: p.factor for p in rows if p.included and p.factor is not None}
                excluded = {p.pins: p.reason for p in rows if not p.included}
                trend, note = exploratory_trend(sorted(by_pin.items()))
                self.result.summaries.append(ManufacturerSummary(
                    cat_key, CATEGORIES[cat_key].label, cfg.baseline, name, dict(sorted(by_pin.items())),
                    dict(sorted(excluded.items())), summarize(list(by_pin.values())), trend, note))
