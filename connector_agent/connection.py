"""Full connection cost: housing + terminals (one per position) + wire seals (sealed) + mating half.

A housing price alone can mislead: terminals are bought per position, sealed systems add a seal per wire, and
the mating half is part of every connection. Components come from Digi-Key's product associations for each
housing and are priced at the volume break closest to the quantity actually needed (housings x positions for
terminals). Nothing is estimated: a component without a usable volume price leaves the total incomplete and the
connection factor is not computed.

Kits are cached in JSON (data/demo/connection_kits.json) so dataset runs need no API calls.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .models import Part, PriceBreak
from .pricing import select_price

HOUSING_WORDS = ("HSG", "HOUSING", "HEADER", "RECEPTACLE HSG", "PLUG HSG", "CONN RCPT", "CONN PLUG", "CONN HEADER")
TERMINAL_WORDS = ("CONTACT", "SOCKET", "TERMINAL", "CRIMP", " PIN ", "PIN CRIMP", "MCON", "TAB ")
SEAL_WORDS = ("SEAL",)
EXCLUDE_WORDS = ("TOOL", "APPLICATOR", "DIE", "EXTRACTION", "INSERTION", "KIT", "CAP ", "COVER", "BOOT",
                 "BACKSHELL", "LABEL", "HOLDER")


def _kind(desc: str) -> Optional[str]:
    d = f" {desc.upper()} "
    if any(w in d for w in EXCLUDE_WORDS):
        return None
    if any(w in d for w in SEAL_WORDS):
        return "seal"
    if any(w in d for w in TERMINAL_WORDS) and not any(w in d for w in ("HSG", "HOUSING")):
        return "terminal"
    return None


def _plating(desc: str) -> str:
    d = desc.upper()
    if "GOLD" in d or " AU" in f" {d}":
        return "gold"
    if "TIN" in d or " SN" in f" {d}":
        return "tin"
    return "unspecified"


@dataclass
class Component:
    role: str  # Housing / Terminal / Wire seal / Mating half
    manufacturer: str
    mpn: str
    description: str
    qty_per_connector: int
    unit_price: Optional[float]
    price_qty: Optional[int]
    package: str = ""
    url: Optional[str] = None
    note: str = ""

    @property
    def line_cost(self) -> Optional[float]:
        return None if self.unit_price is None else self.unit_price * self.qty_per_connector


@dataclass
class ConnectionCost:
    housing: Part
    components: list[Component] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    available: bool = True  # associations were retrieved for this housing
    needs_terminals: bool = True

    @property
    def complete(self) -> bool:
        has_terminal = any(c.role == "Terminal" for c in self.components) or not self.needs_terminals
        return self.available and has_terminal and all(c.unit_price is not None for c in self.components)

    @property
    def total(self) -> Optional[float]:
        return sum(c.line_cost for c in self.components) if self.complete else None

    def role_cost(self, role: str) -> Optional[float]:
        vals = [c.line_cost for c in self.components if c.role == role]
        return None if not vals or any(v is None for v in vals) else sum(vals)


class KitProvider:
    """Associated components per housing, from a JSON cache and (optionally) the live Digi-Key API."""

    def __init__(self, cache_path: Optional[Path] = None, client=None):
        self.cache_path = cache_path
        self.client = client
        self.cache: dict[str, dict] = {}
        if cache_path and Path(cache_path).exists():
            try:
                self.cache = json.loads(Path(cache_path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.cache = {}
        self.dirty = False

    def save(self):
        if self.cache_path and self.dirty:
            Path(self.cache_path).parent.mkdir(parents=True, exist_ok=True)
            Path(self.cache_path).write_text(json.dumps(self.cache, indent=1, sort_keys=True), encoding="utf-8")
            self.dirty = False

    def has(self, mpn: str) -> bool:
        return mpn in self.cache

    def kit(self, mpn: str) -> Optional[dict]:
        """{'associated': [...], 'mating': [...], 'prices': {mpn: [breaks]}} or None when unavailable."""
        if mpn in self.cache:
            return self.cache[mpn]
        if self.client is None:
            return None
        from urllib.parse import quote

        try:
            data, _ = self.client.request("GET", f"/search/{quote(mpn, safe='')}/associations")
        except Exception:  # noqa: BLE001 - reported as unavailable, never fatal
            return None
        pa = data.get("ProductAssociations") or {}
        slim = lambda x: {k: x.get(k) for k in ("ManufacturerProductNumber", "Description", "UnitPrice",
                                                 "QuantityAvailable", "ProductUrl", "DigiKeyProductNumber")} | {
            "Manufacturer": (x.get("Manufacturer") or {}).get("Name", "")}
        rec = {"associated": [slim(x) for x in pa.get("AssociatedProducts") or []],
               "mating": [slim(x) for x in pa.get("MatingProducts") or []], "prices": {}}
        self.cache[mpn] = rec
        self.dirty = True
        return rec

    def series_contacts(self, housing: Part, kind: str) -> list[dict]:
        """Same-series terminals or seals found by a Digi-Key keyword search (cached per housing)."""
        rec = self.kit(housing.mpn)
        if rec is None:
            return []
        key = f"family_{kind}"
        if key not in rec and self.client is not None:
            out: list[dict] = []
            try:
                if "series" not in rec:
                    data, _ = self.client.product_details(housing.mpn)
                    rec["series"] = ((data.get("Product") or {}).get("Series") or {}).get("Name") or ""
                series = series_family(rec.get("series") or "")
                if series:
                    word = "contact" if kind == "terminal" else "seal"
                    data, _ = self.client.keyword_search(f"{series} {word}", [housing.manufacturer_id], limit=50)
                    for x in data.get("Products") or []:
                        cat = x.get("Category") or {}
                        while cat.get("ChildCategories"):
                            cat = cat["ChildCategories"][0]
                        desc = x.get("Description") or {}
                        desc = desc.get("ProductDescription", "") if isinstance(desc, dict) else str(desc)
                        out.append({"ManufacturerProductNumber": x.get("ManufacturerProductNumber"),
                                    "Description": desc, "UnitPrice": x.get("UnitPrice"),
                                    "QuantityAvailable": x.get("QuantityAvailable"), "ProductUrl": x.get("ProductUrl"),
                                    "Manufacturer": (x.get("Manufacturer") or {}).get("Name", ""),
                                    "Series": (x.get("Series") or {}).get("Name", ""), "Category": cat.get("Name", "")})
            except Exception:  # noqa: BLE001 - reported as not found
                out = []
            rec[key] = out
            self.dirty = True
        fam = series_family(rec.get("series") or "").lower()
        want = "contact" if kind == "terminal" else "seal"
        return [x for x in rec.get(key, []) if fam and str(x.get("Series", "")).lower().startswith(fam)
                and want in x.get("Category", "").lower()]

    def breaks(self, rec: dict, mpn: str) -> list[PriceBreak]:
        """Volume price breaks for a component (cached; fetched live when a client is available)."""
        if mpn not in rec["prices"] and self.client is not None:
            try:
                data, _ = self.client.product_details(mpn)
                prod = data.get("Product") or {}
                rows = []
                for v in prod.get("ProductVariations") or []:
                    if v.get("MarketPlace"):
                        continue
                    pkg = (v.get("PackageType") or {}).get("Name") or ""
                    for b in v.get("StandardPricing") or []:
                        rows.append([int(b.get("BreakQuantity") or 0), float(b.get("UnitPrice") or 0), pkg,
                                     v.get("DigiKeyProductNumber") or ""])
                rec["prices"][mpn] = rows
            except Exception:  # noqa: BLE001
                rec["prices"][mpn] = []
            self.dirty = True
        return [PriceBreak(q, p, pkg, dk) for q, p, pkg, dk in rec["prices"].get(mpn, [])]


def series_family(series: str) -> str:
    """Product family without trailing part-number tokens: 'MXP120 34900' -> 'MXP120'."""
    words = [w for w in str(series).split() if w != "-"]
    while len(words) > 1 and words[-1].isdigit():
        words.pop()
    return " ".join(words)


def needs_terminals(housing: Part) -> bool:
    """Crimp housings take loose terminals; board-mount, IDC and FPC parts have contacts built in."""
    term = str(housing.value("termination") or "").lower()
    return "crimp" in term and "housing" in " ".join(housing.category_path).lower()


GENDER_WORDS = {"female": ("SOCKET", "RECEPTACLE", "FEMALE", "RCPT"), "male": ("PIN", "MALE", "TAB", "BLADE")}


def _gender_ok(desc: str, gender: str) -> bool:
    g = gender.lower()
    words = GENDER_WORDS["female"] if g.startswith("female") else GENDER_WORDS["male"] if g.startswith("male") else ()
    return not words or any(w in desc.upper() for w in words)


def _covers_20awg(desc: str) -> bool:
    m = re.search(r"(\d{2})-(\d{2})\s*AWG", desc.upper())
    return bool(m and min(int(m.group(1)), int(m.group(2))) <= 20 <= max(int(m.group(1)), int(m.group(2))))


def _pick(cands: list[dict], plating: Optional[str]) -> Optional[dict]:
    """Lowest single-unit list price among in-stock, priced candidates (preferring the requested plating
    and a 20 AWG wire range, so both sides are compared on the same wire size)."""
    seen, uniq = set(), []
    for c in cands:
        if c["ManufacturerProductNumber"] not in seen:
            seen.add(c["ManufacturerProductNumber"])
            uniq.append(c)
    priced = [c for c in uniq if _f(c.get("UnitPrice"))]
    stocked = [c for c in priced if (c.get("QuantityAvailable") or 0) > 0] or priced
    pref = [c for c in stocked if plating and _plating(c.get("Description") or "") == plating] or stocked
    pref = [c for c in pref if _covers_20awg(c.get("Description") or "")] or pref
    return min(pref, key=lambda c: (_f(c["UnitPrice"]), c["ManufacturerProductNumber"])) if pref else None


def _safe_url(u) -> Optional[str]:
    return u if isinstance(u, str) and u.startswith(("https://", "http://")) else None


def _f(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _seal_qty(desc: str, positions: int) -> int:
    d = desc.upper()
    return 1 if any(w in d for w in ("INTERFACE", "MAT", "FAMILY", "PERIPHERAL", "GASKET")) else positions


def plan_terminal_plating(base_rec: Optional[dict], comp_rec: Optional[dict]) -> Optional[str]:
    """Like-for-like plating: tin when both sides offer tin terminals, else gold when both offer gold."""
    def platings(rec):
        return {_plating(x.get("Description") or "") for x in (rec or {}).get("associated", [])
                if _kind(x.get("Description") or "") == "terminal"}
    a, b = platings(base_rec), platings(comp_rec)
    for p in ("tin", "gold"):
        if p in a and p in b:
            return p
    return None


def build_cost(housing: Part, housing_price, provider: KitProvider, target_qty: int,
               plating: Optional[str], include_seals: bool, include_mating: bool) -> ConnectionCost:
    cc = ConnectionCost(housing, needs_terminals=needs_terminals(housing))
    pins = int(housing.value("positions") or 0)
    cc.components.append(Component("Housing", housing.manufacturer, housing.mpn, housing.description, 1,
                                   housing_price.unit_price if housing_price else None,
                                   housing_price.quantity if housing_price else None,
                                   housing_price.package if housing_price else "", housing.product_url,
                                   "" if housing_price else "No usable housing price"))
    rec = provider.kit(housing.mpn)
    if rec is None:
        cc.available = False
        cc.notes.append("Digi-Key associated components not retrieved for this housing")
        return cc
    assoc = rec.get("associated") or []

    def add(role: str, cand: Optional[dict], per_conn: int, missing: str, how: str = ""):
        if cand is None:
            cc.notes.append(missing)
            return
        need = max(1, target_qty * per_conn)
        sel, why = select_price(provider.breaks(rec, cand["ManufacturerProductNumber"]), need, "USD")
        cc.components.append(Component(
            role, cand.get("Manufacturer") or housing.manufacturer, cand["ManufacturerProductNumber"],
            cand.get("Description") or "", per_conn, sel.unit_price if sel else None, sel.quantity if sel else None,
            sel.package if sel else "", _safe_url(cand.get("ProductUrl")),
            ((how + "; " if how else "") + (f"priced at the break closest to {need:,} units" if sel
                                              else f"volume price unavailable ({why})"))))

    gender = str(housing.value("contact_gender") or "")
    if cc.needs_terminals:
        terms = [x for x in assoc if _kind(x.get("Description") or "") == "terminal"
                 and _gender_ok(x.get("Description") or "", gender)]
        how = "Digi-Key associated product"
        if not terms:
            terms = [x for x in provider.series_contacts(housing, "terminal")
                     if _gender_ok(x.get("Description") or "", gender)]
            how = f"same-family terminal ({series_family(rec.get('series', ''))}) from Digi-Key search"
        add("Terminal", _pick(terms, plating), pins,
            f"{housing.mpn}: no {rec.get('series') or 'same-series'} terminal found on Digi-Key; "
            "full connection cost incomplete", how)
    else:
        cc.notes.append(f"{housing.mpn}: contacts built in (board-mount, IDC or FPC); no separate terminals")
    if include_seals:
        seals = [x for x in assoc if _kind(x.get("Description") or "") == "seal"]
        how = "Digi-Key associated product"
        if not seals:
            seals = provider.series_contacts(housing, "seal")
            how = f"same-family seal ({series_family(rec.get('series', ''))})"
        s = _pick(seals, None)
        add("Wire seal", s, _seal_qty(s.get("Description") or "", pins) if s else pins,
            f"{housing.mpn}: no seal listed for this housing", how)
    if include_mating:
        add("Mating half", _pick(rec.get("mating") or [], None), 1, "No mating half listed",
            "Digi-Key mating product, housing price only (its own terminals, if crimp, not included)")
    return cc


@dataclass
class ConnectionComparison:
    category_label: str
    pins: int
    manufacturer: str
    baseline: ConnectionCost
    comparison: ConnectionCost
    housing_factor: Optional[float]
    connection_factor: Optional[float]
    plating: Optional[str]
    notes: list[str]


def compare_connection(pr, provider: KitProvider, target_qty: int) -> Optional[ConnectionComparison]:
    """Full-connection comparison for one pair (None when the pair has no comparison part)."""
    if pr.comparison is None or pr.baseline is None:
        return None
    brec, crec = provider.kit(pr.baseline.mpn), provider.kit(pr.comparison.mpn)
    plating = plan_terminal_plating(brec, crec)
    sealed = bool(pr.baseline.value("sealed")) and bool(pr.comparison.value("sealed"))

    def has(rec, role, part=None):
        if rec is None:
            return False
        if role == "seal":
            return (any(_kind(x.get("Description") or "") == "seal" for x in rec.get("associated", []))
                    or bool(provider.series_contacts(part, "seal")))
        return bool(rec.get("mating"))

    notes: list[str] = []
    seals = sealed and has(brec, "seal", pr.baseline) and has(crec, "seal", pr.comparison)
    if sealed and not seals:
        notes.append("Wire seals not listed for both housings; excluded from both sides for a like-for-like total")
    mating = has(brec, "mating") and has(crec, "mating")
    if not mating:
        notes.append("Mating half not listed by Digi-Key for both housings; excluded from both sides")
    if plating:
        notes.append(f"Terminals compared like-for-like: {plating} plating, lowest-priced in-stock option listed")
    else:
        notes.append("No common terminal plating listed on both sides; lowest-priced in-stock terminal used")
    b = build_cost(pr.baseline, pr.baseline_price, provider, target_qty, plating, seals, mating)
    c = build_cost(pr.comparison, pr.comparison_price, provider, target_qty, plating, seals, mating)
    cf = (c.total / b.total) if (b.total and c.total) else None
    return ConnectionComparison(pr.category_label, pr.pins, pr.manufacturer, b, c, pr.factor, cf, plating,
                                notes + b.notes + c.notes)


def comparison_rows(items: list[ConnectionComparison]) -> list[dict]:
    rows = []
    for it in items:
        rows.append({
            "Category": it.category_label, "Pins": it.pins, "Manufacturer": it.manufacturer,
            "Baseline housing": it.baseline.housing.mpn, "Comparison housing": it.comparison.housing.mpn,
            "Housing-only factor": None if it.housing_factor is None else round(it.housing_factor, 3),
            "Baseline connection (USD)": None if it.baseline.total is None else round(it.baseline.total, 4),
            "Comparison connection (USD)": None if it.comparison.total is None else round(it.comparison.total, 4),
            "Full-connection factor": None if it.connection_factor is None else round(it.connection_factor, 3),
            "Verdict": verdict(it),
            "Notes": "; ".join(dict.fromkeys(it.notes)),
        })
    return rows


def verdict(it: ConnectionComparison) -> str:
    hf, cf = it.housing_factor, it.connection_factor
    if cf is None:
        return "Incomplete: component price missing"
    if hf is not None and (hf < 1) != (cf < 1):
        return (f"Reverses: {'cheaper' if hf < 1 else 'dearer'} housing, "
                f"{'cheaper' if cf < 1 else 'dearer'} full connection")
    return f"{it.manufacturer} {'cheaper' if cf < 1 else 'more expensive'} by {abs(cf - 1) * 100:.1f}% per connection"


def to_jsonable(items: list[ConnectionComparison]) -> list[dict]:
    out = []
    for it in items:
        d = {k: v for k, v in asdict(it).items() if k not in ("baseline", "comparison")}
        for side in ("baseline", "comparison"):
            cc: ConnectionCost = getattr(it, side)
            d[side] = {"housing": cc.housing.mpn, "total": cc.total,
                       "components": [asdict(c) for c in cc.components], "notes": cc.notes}
        out.append(d)
    return out
