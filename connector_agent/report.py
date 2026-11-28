"""Tables and exports built from a RunResult."""
from __future__ import annotations

import io
import json
import re
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Optional

import pandas as pd

from .agent import PairResult, RunResult
from .models import Part, PriceSelection, Status


_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]00:?00)?")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def nice_time(text, utc: bool = True) -> str:
    """Rewrite ISO-8601 UTC timestamps in text as '28 Nov 2026, 10:17 UTC'."""
    if text is None:
        return ""
    return _ISO.sub(lambda m: f"{int(m.group(3))} {_MONTHS[int(m.group(2)) - 1]} {m.group(1)}, "
                              f"{m.group(4)}:{m.group(5)}" + (" UTC" if utc else ""), str(text))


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
            "Baseline datasheet status": pr.baseline.datasheet_status if pr.baseline else None,
            "Comparison datasheet status": pr.comparison.datasheet_status if pr.comparison else None,
            "Baseline retrieved (UTC)": nice_time(pr.baseline.retrieved_at, False) if pr.baseline else None,
            "Comparison retrieved (UTC)": nice_time(pr.comparison.retrieved_at, False) if pr.comparison else None,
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
                             "Retrieved (UTC)": nice_time(part.retrieved_at, False)})
            for b in sorted(part.price_breaks, key=lambda x: (x.package, x.quantity)):
                chosen = bool(sel and b.quantity == sel.quantity and b.digikey_pn == sel.digikey_pn
                              and b.package == sel.package)
                rows.append({"Role": role, "Manufacturer": part.manufacturer, "MPN": part.mpn,
                             "Digi-Key PN": b.digikey_pn, "Packaging": b.package, "Break quantity": b.quantity,
                             "Unit price": b.unit_price, "Currency": part.currency,
                             "Selected": "Yes" if chosen else "", "Retrieved (UTC)": nice_time(part.retrieved_at, False)})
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


_HEADER_FILL = "1F3A5F"
_BAND_FILL = "F3F6FA"
_STATUS_FILL = {"Match": "DCFCE7", "Match (inferred)": "ECFDF5", "Partial": "FEF3C7",
                "Conflict": "FEE2E2", "Unknown": "E5E7EB", "Yes": "DCFCE7", "No": "FEE2E2",
                "High": "DCFCE7", "Medium": "FEF3C7", "Low": "FEE2E2"}


def _style_sheet(ws, title: str, subtitle: str):
    """Title rows, styled header, banding, number formats, links, filters and frozen panes."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    n_cols = ws.max_column
    ws.insert_rows(1, 2)
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14, color=_HEADER_FILL)
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, size=9, color="64748B")
    thin = Side(style="thin", color="D0D7E2")
    header_row = 3
    for c in ws[header_row]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=_HEADER_FILL)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(bottom=thin)
    ws.row_dimensions[header_row].height = 32
    headers = {c.column: str(c.value or "") for c in ws[header_row]}
    for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row):
        banded = (row[0].row - header_row) % 2 == 0
        for c in row:
            h = headers.get(c.column, "")
            if c.data_type == "f":  # formula-injection guard: listing text stays text
                c.data_type = "s"
            c.alignment = Alignment(vertical="top", wrap_text=True)
            c.border = Border(bottom=Side(style="hair", color="E2E8F0"))
            if banded:
                c.fill = PatternFill("solid", fgColor=_BAND_FILL)
            fill = _STATUS_FILL.get(str(c.value)) if h in ("Status", "Confidence", "In average", "Selected") else None
            if fill:
                c.fill = PatternFill("solid", fgColor=fill)
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                if "price" in h.lower() or h == "Unit price":
                    c.number_format = "#,##0.0000"
                elif h == "Factor":
                    c.number_format = "0.000"
                elif h == "Match %":
                    c.number_format = "0.0"
                elif "quantity" in h.lower() or h == "Pins":
                    c.number_format = "#,##0"
                c.alignment = Alignment(horizontal="right", vertical="top")
            if isinstance(c.value, str) and c.value.startswith(("https://", "http://")):
                c.hyperlink = c.value
                c.value = "Datasheet" if "datasheet" in h.lower() else "Digi-Key"
                c.font = Font(color="2563EB", underline="single")
    for col in range(1, n_cols + 1):
        letter = get_column_letter(col)
        longest = max((len(str(ws.cell(r, col).value or "")) for r in range(header_row, min(ws.max_row, 300) + 1)),
                      default=10)
        ws.column_dimensions[letter].width = min(max(11, longest + 2), 55)
    ws.freeze_panes = ws.cell(header_row + 1, 1)
    if ws.max_row > header_row:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(n_cols)}{ws.max_row}"
    ws.sheet_view.showGridLines = False


def to_excel(res: RunResult) -> bytes:
    buf = io.BytesIO()
    sub = (f"Baseline {res.config.baseline} vs {', '.join(res.config.comparisons)} · target "
           f"{res.config.target_qty:,} units · {res.currency} · {nice_time(res.source_description)} · "
           f"run {nice_time(res.started_at)}")
    sheets = [
        ("Manufacturer summary", summary_table(res), "Manufacturer price-factor summary"),
        ("Spec match & pricing", pairs_table(res), "Specification match and pricing by pin count"),
        ("Field-by-field evidence", specs_long_table(res), "Characteristic-level comparison with sources"),
        ("Price breaks", all_price_breaks_table(res), "All listed Digi-Key price breaks (selected break marked)"),
        ("Run info", pd.DataFrame([
            {"Item": "Data source", "Value": nice_time(res.source_description)},
            {"Item": "Baseline manufacturer", "Value": res.config.baseline},
            {"Item": "Comparison manufacturers", "Value": ", ".join(res.config.comparisons)},
            {"Item": "Currency", "Value": res.currency},
            {"Item": "Target quantity", "Value": res.config.target_qty},
            {"Item": "Minimum confidence in averages", "Value": res.config.min_confidence.value},
            {"Item": "Factor definition", "Value": "Comparison unit price ÷ baseline unit price"},
            {"Item": "Run started (UTC)", "Value": nice_time(res.started_at, False)},
            {"Item": "Run finished (UTC)", "Value": nice_time(res.finished_at, False)},
        ]), "Run parameters and definitions"),
    ]
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df, title in sheets:
            df.to_excel(xw, sheet_name=name, index=False)
            _style_sheet(xw.book[name], title, sub)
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


INTERNAL_RUN_KEYS = ("trace", "catalog", "resolved_manufacturers")
INTERNAL_PAIR_KEYS = ("baseline_reason", "selection_reason", "rejection_reasons", "candidates_found",
                      "candidates_eligible", "candidates_accepted")


def to_json(res: RunResult) -> str:
    """Results for systems integration; the agent's internal decision log is not exported."""
    data = _jsonable(res)
    for k in INTERNAL_RUN_KEYS:
        data.pop(k, None)
    for p in data.get("pairs", []):
        for k in INTERNAL_PAIR_KEYS:
            p.pop(k, None)
        if isinstance(p.get("match"), dict):
            p["match"].pop("confidence_reason", None)
    return json.dumps(data, indent=2, default=str)


def to_markdown(res: RunResult) -> str:
    pairs = pairs_table(res)
    lines = [
        "# Connector Manufacturer Price Factor Report",
        *(["", "> **SYNTHETIC demo data** — invented parts and prices; not for pricing decisions."]
          if res.origin == "synthetic" else []),
        "",
        f"- **Baseline:** {res.config.baseline}",
        f"- **Compared:** {', '.join(res.config.comparisons)}",
        f"- **Target quantity:** {res.config.target_qty:,} · **Currency:** {res.currency}",
        f"- **Source:** {nice_time(res.source_description)} · run {nice_time(res.started_at)}",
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
            lines.append(f"- {_md_cell(p.manufacturer)} {_md_cell(p.mpn)}: {dk} · {ds} · retrieved {nice_time(p.retrieved_at)}")
    return "\n".join(lines)
