"""Tables and exports built from a RunResult."""
from __future__ import annotations

import io
import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Optional

import pandas as pd

from .agent import PairResult, RunResult
from .models import Part, PriceSelection, Status


def _money(p: Optional[PriceSelection]) -> Optional[float]:
    return None if p is None else round(p.unit_price, 5)


def _part_cell(p: Optional[Part]) -> str:
    return "—" if p is None else f"{p.manufacturer} {p.mpn} (DK {p.digikey_pn or '—'})"


def differences_text(pr: PairResult, limit: int = 6) -> str:
    if pr.match is None:
        return pr.reason
    items = []
    for f in pr.match.issues():
        if f.status == Status.UNKNOWN:
            items.append(f"{f.label}: Unknown ({f.note.lower()})")
        elif f.status == Status.MATCH:
            items.append(f"{f.label}: inferred")
        else:
            b = f.baseline.display() if f.baseline else "?"
            c = f.comparison.display() if f.comparison else "?"
            items.append(f"{f.label} [{f.status.value}]: {b} vs {c}")
    more = len(items) - limit
    text = "; ".join(items[:limit])
    return text + (f"; +{more} more" if more > 0 else "") if items else "None"


def pairs_table(res: RunResult) -> pd.DataFrame:
    rows = []
    for pr in res.pairs:
        sel_qty = None
        if pr.baseline_price and pr.comparison_price:
            q = {pr.baseline_price.quantity, pr.comparison_price.quantity}
            sel_qty = " / ".join(f"{x:,}" for x in sorted(q))
        elif pr.baseline_price:
            sel_qty = f"{pr.baseline_price.quantity:,} (baseline)"
        rows.append({
            "Category": pr.category_label,
            "Pins": pr.pins,
            "Manufacturer": pr.manufacturer,
            "Baseline part": _part_cell(pr.baseline),
            "Comparison part": _part_cell(pr.comparison),
            "Match %": None if pr.match is None else pr.match.score_pct,
            "Confidence": None if pr.match is None else pr.match.confidence.value,
            "Differences or unknowns": differences_text(pr),
            "Selected quantity": sel_qty,
            f"Baseline price ({res.currency})": _money(pr.baseline_price),
            f"Comparison price ({res.currency})": _money(pr.comparison_price),
            "Factor": None if pr.factor is None else round(pr.factor, 3),
            "In average": "Yes" if pr.included else "No",
            "Flags / exclusion reason": "; ".join(pr.flags + ([pr.reason] if pr.reason else [])),
            "Baseline Digi-Key link": pr.baseline.product_url if pr.baseline else None,
            "Baseline datasheet": pr.baseline.datasheet_url if pr.baseline else None,
            "Comparison Digi-Key link": pr.comparison.product_url if pr.comparison else None,
            "Comparison datasheet": pr.comparison.datasheet_url if pr.comparison else None,
            "Baseline retrieved (UTC)": pr.baseline.retrieved_at if pr.baseline else None,
            "Comparison retrieved (UTC)": pr.comparison.retrieved_at if pr.comparison else None,
            "Currency": res.currency,
        })
    return pd.DataFrame(rows)


def all_price_breaks_table(res: RunResult) -> pd.DataFrame:
    """Every listed price break of every selected part, with the selected break marked."""
    rows, seen = [], set()
    for pr in res.pairs:
        for role, part, sel in (("Baseline", pr.baseline, pr.baseline_price),
                                ("Comparison", pr.comparison, pr.comparison_price)):
            if part is None or (part.manufacturer, part.mpn) in seen:
                continue
            seen.add((part.manufacturer, part.mpn))
            if not part.price_breaks:
                rows.append({"Role": role, "Manufacturer": part.manufacturer, "MPN": part.mpn,
                             "Digi-Key PN": part.digikey_pn, "Packaging": "—", "Break quantity": None,
                             "Unit price": None, "Currency": part.currency, "Selected": "Price unavailable",
                             "Retrieved (UTC)": part.retrieved_at})
            for b in sorted(part.price_breaks, key=lambda x: (x.package, x.quantity)):
                chosen = bool(sel and b.quantity == sel.quantity and b.digikey_pn == sel.digikey_pn
                              and b.package == sel.package)
                rows.append({"Role": role, "Manufacturer": part.manufacturer, "MPN": part.mpn,
                             "Digi-Key PN": b.digikey_pn, "Packaging": b.package, "Break quantity": b.quantity,
                             "Unit price": b.unit_price, "Currency": part.currency,
                             "Selected": "Yes" if chosen else "", "Retrieved (UTC)": part.retrieved_at})
    return pd.DataFrame(rows)


def _fmt(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 3)


def summary_table(res: RunResult) -> pd.DataFrame:
    rows = []
    for s in res.summaries:
        n_total = len(res.config.pins)
        rows.append({
            "Category": s.category_label,
            "Baseline": s.baseline,
            "Comparison manufacturer": s.manufacturer,
            "Pin counts included": f"{s.summary.n} of {n_total}",
            "Average factor": _fmt(s.summary.mean),
            "Median factor": _fmt(s.summary.median),
            "Factor range": (f"{s.summary.minimum:.3f} – {s.summary.maximum:.3f}" if s.summary.n else "—"),
            "Factors by pin": ", ".join(f"{p}p: {f:.3f}" for p, f in s.factors_by_pin.items()) or "—",
            "Excluded pin counts": "; ".join(f"{p}p: {r}" for p, r in s.excluded.items()) or "—",
        })
    return pd.DataFrame(rows)


def spec_table(pr: PairResult) -> pd.DataFrame:
    if pr.match is None:
        return pd.DataFrame()
    rows = []
    for f in pr.match.fields:
        rows.append({
            "Tier": f.tier.value,
            "Characteristic": f.label,
            "Baseline value": f.baseline.display() if f.baseline else "Unknown",
            "Comparison value": f.comparison.display() if f.comparison else "Unknown",
            "Status": f.status.value + (" (inferred)" if f.inferred and f.status == Status.MATCH else ""),
            "Note": f.note,
            "Baseline source": f.baseline.source if f.baseline else "—",
            "Comparison source": f.comparison.source if f.comparison else "—",
        })
    return pd.DataFrame(rows)


def price_breaks_table(p: Optional[PriceSelection]) -> pd.DataFrame:
    if p is None:
        return pd.DataFrame()
    return pd.DataFrame([
        {"Quantity": b.quantity, "Unit price": b.unit_price, "Packaging": b.package, "Digi-Key PN": b.digikey_pn,
         "Selected": "◀" if (b.quantity == p.quantity and b.digikey_pn == p.digikey_pn) else ""}
        for b in p.all_breaks
    ])


def trace_table(res: RunResult) -> pd.DataFrame:
    return pd.DataFrame([{"Time (UTC)": t.time, "Level": t.level, "Step": t.step, "Message": t.message}
                         for t in res.trace])


def specs_long_table(res: RunResult) -> pd.DataFrame:
    frames = []
    for pr in res.pairs:
        df = spec_table(pr)
        if df.empty:
            continue
        df.insert(0, "Comparison part", pr.comparison.mpn)
        df.insert(0, "Baseline part", pr.baseline.mpn)
        df.insert(0, "Manufacturer", pr.manufacturer)
        df.insert(0, "Pins", pr.pins)
        df.insert(0, "Category", pr.category_label)
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def to_excel(res: RunResult) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        summary_table(res).to_excel(xw, sheet_name="Manufacturer summary", index=False)
        pairs_table(res).to_excel(xw, sheet_name="Spec match & pricing", index=False)
        specs_long_table(res).to_excel(xw, sheet_name="Field-by-field evidence", index=False)
        all_price_breaks_table(res).to_excel(xw, sheet_name="Price breaks", index=False)
        trace_table(res).to_excel(xw, sheet_name="Agent trace", index=False)
        pd.DataFrame([
            {"Item": "Data source", "Value": res.source_description},
            {"Item": "Currency", "Value": res.currency},
            {"Item": "Target quantity", "Value": res.config.target_qty},
            {"Item": "Minimum confidence in averages", "Value": res.config.min_confidence.value},
            {"Item": "Run started (UTC)", "Value": res.started_at},
            {"Item": "Run finished (UTC)", "Value": res.finished_at},
        ]).to_excel(xw, sheet_name="Run info", index=False)
        for ws in xw.book.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    # Formula injection guard: listing text such as "=HYPERLINK(...)" must stay text.
                    if c.data_type == "f":
                        c.data_type = "s"
            for col in ws.columns:
                width = max(len(str(c.value or "")) for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 70)
    return buf.getvalue()


def _md_cell(v):
    if isinstance(v, str):
        return v.replace("|", "\\|").replace("\n", " ")
    return v


def _jsonable(o):
    if isinstance(o, Enum):
        return o.value
    if is_dataclass(o):
        return {k: _jsonable(v) for k, v in asdict(o).items()}
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    return o


def to_json(res: RunResult) -> str:
    return json.dumps(_jsonable(res), indent=2, default=str)


def to_markdown(res: RunResult) -> str:
    pairs = pairs_table(res)
    lines = [
        "# Connector manufacturer price factors",
        *(["", "> **SYNTHETIC demo data** — invented parts and prices; not for pricing decisions."]
          if res.origin == "synthetic" else []),
        "",
        f"- **Baseline:** {res.config.baseline}",
        f"- **Compared:** {', '.join(res.config.comparisons)}",
        f"- **Target quantity:** {res.config.target_qty:,} · **Currency:** {res.currency}",
        f"- **Source:** {res.source_description} · run {res.started_at} UTC",
        "",
        "## Manufacturer summary",
        "",
        summary_table(res).map(_md_cell).to_markdown(index=False),
        "",
        "## Specification match and pricing",
        "",
        pairs.drop(columns=[c for c in pairs.columns if "link" in c or "datasheet" in c])
        .map(_md_cell).to_markdown(index=False),
        "",
        "## Sources",
        "",
    ]
    seen = set()
    for pr in res.pairs:
        for p in (pr.baseline, pr.comparison):
            if p is None or (p.manufacturer, p.mpn) in seen:
                continue
            seen.add((p.manufacturer, p.mpn))
            dk = f"[Digi-Key]({p.product_url})" if p.product_url else "Digi-Key link not available"
            ds = f"[Datasheet]({p.datasheet_url})" if p.datasheet_url else "datasheet link not available"
            lines.append(f"- {_md_cell(p.manufacturer)} {_md_cell(p.mpn)}: {dk} · {ds} · retrieved {p.retrieved_at}")
    return "\n".join(lines)
