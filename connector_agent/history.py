"""Price history and alerts.

Each run can be recorded as a compact JSON file (data/history/YYYY-MM-DD_HHMM.json): factors per pair and, per part,
the price at the target break, stock and lifecycle status. A weekly GitHub Actions job records the live API.
Alerts compare the latest two records (or the current run with the latest record):
  * price change of 5% or more on any part;
  * stock drop of 50% or more, or stock falling below the target quantity;
  * lifecycle change away from Active;
  * factor change of 0.05 or more for a pair.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

PRICE_ALERT = 0.05
STOCK_DROP = 0.5
FACTOR_ALERT = 0.05


def record(res) -> dict:
    parts: dict[str, dict] = {}
    pairs = []
    for pr in res.pairs:
        for part, sel in ((pr.baseline, pr.baseline_price), (pr.comparison, pr.comparison_price)):
            if part is not None:
                parts[f"{part.manufacturer}|{part.mpn}"] = {
                    "manufacturer": part.manufacturer, "mpn": part.mpn,
                    "price": None if sel is None else round(sel.unit_price, 6),
                    "break": None if sel is None else sel.quantity,
                    "stock": part.quantity_available, "status": part.status, "url": part.product_url}
        pairs.append({"key": f"{pr.category}|{pr.pins}|{pr.manufacturer}", "category": pr.category_label,
                      "pins": pr.pins, "manufacturer": pr.manufacturer,
                      "baseline": pr.baseline.mpn if pr.baseline else None,
                      "comparison": pr.comparison.mpn if pr.comparison else None,
                      "factor": None if pr.factor is None else round(pr.factor, 5), "included": pr.included})
    when = res.started_at or datetime.now(timezone.utc).isoformat()
    if res.origin == "snapshot":  # a recorded dataset is dated by its retrieval, not by the replay
        m = re.search(r"\d{4}-\d{2}-\d{2}T[\d:]+(?:\.\d+)?(?:[+-]\d{2}:\d{2}|Z)?", res.source_description or "")
        when = m.group(0) if m else when
    return {"date": when[:10], "recorded_at": when, "source": res.source_description, "baseline": res.config.baseline,
            "target_qty": res.config.target_qty, "currency": res.currency, "pairs": pairs, "parts": parts}


def save(res, folder: Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rec = record(res)
    stamp = rec["recorded_at"][:16].replace(":", "").replace("T", "_")  # several runs per day never overwrite
    path = folder / f"{stamp}.json"
    path.write_text(json.dumps(rec, indent=1, sort_keys=True), encoding="utf-8")
    return path


def load(folder: Path) -> list[dict]:
    out = []
    for f in sorted(Path(folder).glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda r: r.get("recorded_at", ""))


def alerts(prev: dict, cur: dict) -> pd.DataFrame:
    rows = []
    target = cur.get("target_qty") or 1
    for key, p in cur.get("parts", {}).items():
        o = prev.get("parts", {}).get(key)
        if not o:
            continue
        name = f"{p['manufacturer']} {p['mpn']}"
        if o.get("price") and p.get("price"):
            ch = p["price"] / o["price"] - 1
            if abs(ch) >= PRICE_ALERT:
                rows.append(("High" if ch > 0 else "Info", "Price change", name,
                             f"{o['price']:.4f} → {p['price']:.4f} ({ch * 100:+.1f}%)"))
        os_, ns = o.get("stock"), p.get("stock")
        if isinstance(os_, int) and isinstance(ns, int):
            if os_ > 0 and ns <= os_ * (1 - STOCK_DROP):
                rows.append(("High" if ns < target else "Medium", "Stock drop", name, f"{os_:,} → {ns:,}"))
            elif os_ >= target > ns:
                rows.append(("High", "Stock below target", name, f"{ns:,} in stock, {target:,} needed"))
        if (o.get("status") or "").lower().startswith("active") and not (p.get("status") or "").lower().startswith("active"):
            rows.append(("High", "Lifecycle change", name, f"{o.get('status')} → {p.get('status')}"))
    prev_pairs = {r["key"]: r for r in prev.get("pairs", [])}
    for r in cur.get("pairs", []):
        o = prev_pairs.get(r["key"])
        if o and o.get("factor") and r.get("factor") and abs(r["factor"] - o["factor"]) >= FACTOR_ALERT:
            rows.append(("Medium", "Factor change", f"{r['category']} · {r['pins']} pins · {r['manufacturer']}",
                         f"{o['factor']:.3f} → {r['factor']:.3f}"))
        if o and o.get("comparison") and r.get("comparison") and o["comparison"] != r["comparison"]:
            rows.append(("Info", "Selected part changed", f"{r['category']} · {r['pins']} pins · {r['manufacturer']}",
                         f"{o['comparison']} → {r['comparison']}"))
    df = pd.DataFrame(rows, columns=["Severity", "Alert", "Item", "Detail"])
    order = {"High": 0, "Medium": 1, "Info": 2}
    return df.sort_values("Severity", key=lambda s: s.map(order)).reset_index(drop=True) if not df.empty else df


def factor_series(records: list[dict]) -> pd.DataFrame:
    rows = []
    for rec in records:
        for p in rec.get("pairs", []):
            if p.get("factor") is not None and p.get("included"):
                rows.append({"Date": rec.get("recorded_at", rec["date"])[:16], "Category": p["category"], "Manufacturer": p["manufacturer"],
                             "Pins": p["pins"], "Factor": p["factor"]})
    if not rows:
        return pd.DataFrame(columns=["Date", "Category", "Manufacturer", "Mean factor"])
    df = pd.DataFrame(rows)
    return df.groupby(["Date", "Category", "Manufacturer"])["Factor"].mean().reset_index(name="Mean factor")


def latest_before(records: list[dict], cur: dict) -> Optional[dict]:
    """The most recent record older than the current run (or the second-latest when dates match)."""
    older = [r for r in records if r.get("recorded_at", "") < cur.get("recorded_at", "")]
    return older[-1] if older else None
