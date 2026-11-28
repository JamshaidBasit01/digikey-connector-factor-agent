"""BOM analysis: cross-reference a whole parts list in one run.

Input: CSV or Excel with a manufacturer part number column (MPN / Part Number / Mfr Part ...), optional
Manufacturer and Quantity columns. For each line the agent:
  1. finds the part on Digi-Key (dataset or live product details);
  2. identifies its connector category and position count from the listing;
  3. searches each comparison manufacturer, rejects must-match conflicts and picks the best equivalent with the
     same rules as the factor analysis;
  4. prices both at the break closest to the line quantity and computes the saving.
Totals count only equivalents at or above the minimum confidence. Lines are capped for cost control.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

import pandas as pd

from .agent import ConnectorFactorAgent, RunConfig, RunResult, _now
from .categories import CATEGORIES
from .models import CONFIDENCE_RANK, Confidence
from .pricing import select_price

MAX_LINES = 150
MPN_ALIASES = ("mpn", "manufacturer part number", "mfr part number", "mfr part #", "mfr. part #", "mfr pn",
               "manufacturer part no", "part number", "part no", "part #", "pn")
QTY_ALIASES = ("quantity", "qty", "annual quantity", "annual usage", "usage", "eau", "volume")
MFR_ALIASES = ("manufacturer", "mfr", "mfg", "manufacturer name", "brand")


@dataclass
class BomLine:
    line: int
    mpn: str
    manufacturer: str
    qty: int
    reference: str = ""


@dataclass
class BomRow:
    line: BomLine
    status: str
    category: str = ""
    pins: Optional[int] = None
    part: object = None
    price: object = None
    options: list[dict] = field(default_factory=list)  # per comparison manufacturer
    best: Optional[dict] = None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", str(s).lower()).strip()


def _find(cols: list[str], aliases) -> Optional[str]:
    normed = {c: _norm(c) for c in cols}
    for a in aliases:
        for c, n in normed.items():
            if n == _norm(a):
                return c
    for a in aliases:
        for c, n in normed.items():
            if _norm(a) in n:
                return c
    return None


def parse(data: bytes, filename: str) -> tuple[list[BomLine], list[str]]:
    """Read a BOM file. Returns (lines, warnings)."""
    warnings: list[str] = []
    name = filename.lower()
    try:
        if name.endswith((".xlsx", ".xlsm", ".xls")):
            df = pd.read_excel(io.BytesIO(data), dtype=str)
        else:
            text = data.decode("utf-8-sig", errors="replace")
            df = pd.read_csv(io.StringIO(text), dtype=str, sep=None, engine="python")
    except Exception:  # noqa: BLE001
        return [], ["The file could not be read. Upload a CSV or Excel (.xlsx) file with a part number column."]
    df = df.dropna(how="all")
    cols = [str(c) for c in df.columns]
    mpn_col = _find(cols, MPN_ALIASES)
    if mpn_col is None:
        return [], ["No part number column found. Name it 'MPN' or 'Manufacturer Part Number'."]
    qty_col, mfr_col = _find(cols, QTY_ALIASES), _find(cols, MFR_ALIASES)
    if qty_col is None:
        warnings.append("No quantity column found; 2,500 units used for every line.")
    lines: list[BomLine] = []
    seen: dict[str, BomLine] = {}
    for i, row in enumerate(df.to_dict("records"), start=1):
        mpn = re.sub(r"\s+", "", str(row.get(mpn_col) or "")).strip()
        if not mpn or mpn.lower() == "nan":
            continue
        q = 2500
        if qty_col:
            try:
                q = max(1, int(float(str(row.get(qty_col)).replace(",", ""))))
            except (TypeError, ValueError):
                warnings.append(f"Row {i}: quantity not a number; 2,500 used.")
        mfr = str(row.get(mfr_col) or "").strip() if mfr_col else ""
        mfr = "" if mfr.lower() == "nan" else mfr
        key = mpn.lower()
        if key in seen:
            seen[key].qty += q
            warnings.append(f"Row {i}: {mpn} repeated; quantities combined.")
            continue
        bl = BomLine(i, mpn[:60], mfr[:80], q)
        seen[key] = bl
        lines.append(bl)
    if len(lines) > MAX_LINES:
        warnings.append(f"{len(lines)} lines found; the first {MAX_LINES} are analysed.")
        lines = lines[:MAX_LINES]
    return lines, warnings


def template_csv() -> str:
    return "MPN,Manufacturer,Quantity,Reference\n1-1670915-1,TE Connectivity,2500,J1\n2141466-1,TE Connectivity,5000,J2\n"


def analyse(source, lines: list[BomLine], comparisons: list[str], min_conf: Confidence = Confidence.MEDIUM,
            datasheets=None, progress: Optional[Callable[[float, str], None]] = None) -> list[BomRow]:
    progress = progress or (lambda f, m: None)
    agent = ConnectorFactorAgent(source, datasheets=datasheets)
    cfg = RunConfig(baseline="", comparisons=comparisons, min_confidence=min_conf)
    agent.result = RunResult(cfg, source.description, source.origin, source.currency, _now())
    comp_ids = {n: {str(m["Id"]) for m in agent._resolve(n)} for n in comparisons}
    out: list[BomRow] = []
    for i, bl in enumerate(lines, start=1):
        progress(i / max(1, len(lines)), f"Line {bl.line}: {bl.mpn}")
        hits = source.lookup(bl.mpn)
        if bl.manufacturer and len(hits) > 1:
            hits = [h for h in hits if bl.manufacturer.lower()[:4] in h.manufacturer.lower()] or hits
        if not hits:
            out.append(BomRow(bl, "Part not found on Digi-Key"))
            continue
        part = hits[0]
        pins = part.value("positions")
        if not part.in_scope:
            out.append(BomRow(bl, "Not a connector body (accessory or out-of-scope category)", part=part))
            continue
        cat = next((c for c in CATEGORIES.values() if c.membership(part)[0]), None)
        if cat is None or not pins:
            out.append(BomRow(bl, "Connector category or position count not listed", part=part))
            continue
        price, why = select_price(part.price_breaks, bl.qty, part.currency)
        row = BomRow(bl, "Analysed", cat.label, int(pins), part, price)
        cfg.target_qty = bl.qty
        for name, all_ids in comp_ids.items():
            ids = all_ids - {part.manufacturer_id}
            if not all_ids:
                row.options.append({"manufacturer": name, "status": "Manufacturer not listed on Digi-Key"})
                continue
            if not ids:
                row.options.append({"manufacturer": name, "status": "Same manufacturer as the BOM part"})
                continue
            found = source.search(cat, int(pins), sorted(ids), cfg.max_results_per_search, lambda lv, m: None)
            elig = agent._eligible(found, cat, int(pins), ids, f"BOM {bl.mpn} · {name}")
            acc, rej = agent._candidates(part, elig, cat.key)
            if not acc:
                row.options.append({"manufacturer": name, "status": "No equivalent with matching key specifications"
                                    if elig else "No part found for this category and pin count"})
                continue
            c = acc[0]
            low = CONFIDENCE_RANK[c.match.confidence] < CONFIDENCE_RANK[min_conf]
            opt = {"manufacturer": name, "part": c.part, "match": c.match, "price": c.price,
                   "status": (f"Equivalent below minimum confidence ({c.match.confidence.value})" if low
                              else "Equivalent found" if c.price else "Equivalent found; no usable price")}
            if price and c.price and price.currency == c.price.currency:
                opt["saving_unit"] = price.unit_price - c.price.unit_price
                opt["factor"] = c.price.unit_price / price.unit_price
            row.options.append(opt)
        ok = [o for o in row.options if o.get("factor") is not None
              and CONFIDENCE_RANK[o["match"].confidence] >= CONFIDENCE_RANK[min_conf]]
        if ok:
            row.best = max(ok, key=lambda o: (o["saving_unit"], CONFIDENCE_RANK[o["match"].confidence]))
        out.append(row)
    return out


def lines_table(rows: list[BomRow]) -> pd.DataFrame:
    recs = []
    for r in rows:
        b = r.best
        base = r.price.unit_price if r.price else None
        recs.append({
            "Line": r.line.line, "BOM part": r.line.mpn, "Manufacturer": r.part.manufacturer if r.part else r.line.manufacturer,
            "Quantity": r.line.qty, "Category": r.category or "—", "Pins": r.pins,
            "Unit price (USD)": None if base is None else round(base, 5),
            "Line cost (USD)": None if base is None else round(base * r.line.qty, 2),
            "Best equivalent": f"{b['part'].manufacturer} {b['part'].mpn}" if b else "—",
            "Equivalent price (USD)": round(b["price"].unit_price, 5) if b else None,
            "Match %": round(b["match"].score_pct, 1) if b else None,
            "Confidence": b["match"].confidence.value if b else "—",
            "Saving (USD)": round(b["saving_unit"] * r.line.qty, 2) if b else None,
            "Factor": round(b["factor"], 3) if b else None,
            "Status": r.status if r.status != "Analysed" else (
                "Cheaper equivalent" if b and b["saving_unit"] > 0 else
                "BOM part already lowest" if b else
                "; ".join(f"{o['manufacturer']}: {o['status']}" for o in r.options) or "No equivalent"),
            "Equivalent link": b["part"].product_url if b else None,
        })
    return pd.DataFrame(recs)


def options_table(rows: list[BomRow]) -> pd.DataFrame:
    recs = []
    for r in rows:
        for o in r.options:
            recs.append({"Line": r.line.line, "BOM part": r.line.mpn, "Manufacturer": o["manufacturer"],
                         "Equivalent": o["part"].mpn if "part" in o else "—", "Status": o["status"],
                         "Match %": round(o["match"].score_pct, 1) if "match" in o else None,
                         "Confidence": o["match"].confidence.value if "match" in o else "—",
                         "Price (USD)": round(o["price"].unit_price, 5) if o.get("price") else None,
                         "Factor": round(o["factor"], 3) if o.get("factor") is not None else None})
    return pd.DataFrame(recs)


def totals(rows: list[BomRow]) -> dict:
    spend = sum(r.price.unit_price * r.line.qty for r in rows if r.price)
    savings = sum(max(0.0, r.best["saving_unit"]) * r.line.qty for r in rows if r.best)
    return {"lines": len(rows), "analysed": sum(r.status == "Analysed" for r in rows),
            "with_equivalent": sum(r.best is not None for r in rows),
            "cheaper": sum(1 for r in rows if r.best and r.best["saving_unit"] > 0),
            "spend": spend, "savings": savings, "savings_pct": (savings / spend * 100) if spend else 0.0}
