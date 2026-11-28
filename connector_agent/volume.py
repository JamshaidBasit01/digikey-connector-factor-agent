"""Volume curve: the factor at every quantity, using the Digi-Key price tier that applies at that quantity.

At quantity Q a buyer pays the unit price of the largest listed break that is <= Q (per packaging; the lowest
packaging price is used, Digi-Reel excluded). Below a part's smallest break no price applies and the point is
left empty, never estimated.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

from .models import PriceBreak
from .pricing import EXCLUDED_PACKAGING

STANDARD_QTYS = [1, 10, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000]


def tier_price(breaks: list[PriceBreak], qty: int) -> Optional[tuple[float, int, str]]:
    """(unit price, break quantity, package) that applies when buying ``qty`` units, or None."""
    best: Optional[tuple[float, int, str]] = None
    by_pkg: dict[str, PriceBreak] = {}
    for b in breaks:
        if b.quantity <= 0 or not b.unit_price or b.unit_price <= 0:
            continue
        if any(x in b.package.lower() for x in EXCLUDED_PACKAGING) or b.quantity > qty:
            continue
        cur = by_pkg.get(b.package)
        if cur is None or b.quantity > cur.quantity:
            by_pkg[b.package] = b
    for b in by_pkg.values():
        if best is None or b.unit_price < best[0]:
            best = (b.unit_price, b.quantity, b.package)
    return best


def pair_curve(pr, qtys: list[int] = STANDARD_QTYS) -> pd.DataFrame:
    rows = []
    for q in qtys:
        b = tier_price(pr.baseline.price_breaks, q) if pr.baseline else None
        c = tier_price(pr.comparison.price_breaks, q) if pr.comparison else None
        rows.append({"Quantity": q,
                     "Baseline unit price": None if b is None else b[0],
                     "Comparison unit price": None if c is None else c[0],
                     "Factor": None if (b is None or c is None) else c[0] / b[0]})
    return pd.DataFrame(rows)


def crossovers(df: pd.DataFrame, manufacturer: str, baseline: str) -> list[str]:
    """Plain-language statements of where the cheaper supplier changes."""
    pts = [(int(r.Quantity), float(r.Factor)) for r in df.itertuples() if pd.notna(r.Factor)]
    if not pts:
        return ["No quantity has prices listed for both parts."]
    out = []
    for (q0, f0), (q1, f1) in zip(pts, pts[1:]):
        if (f0 < 1) != (f1 < 1):
            cheaper = manufacturer if f1 < 1 else baseline
            out.append(f"From {q1:,} units {cheaper} becomes cheaper (factor {f0:.3f} at {q0:,} → {f1:.3f} at {q1:,}).")
    if not out:
        who = manufacturer if pts[0][1] < 1 else baseline
        lo, hi = min(f for _, f in pts), max(f for _, f in pts)
        out.append(f"{who} is cheaper at every listed quantity from {pts[0][0]:,} to {pts[-1][0]:,} units "
                   f"(factor {lo:.3f}–{hi:.3f}); no crossover.")
    return out


def manufacturer_curves(pairs, qtys: list[int] = STANDARD_QTYS) -> pd.DataFrame:
    """Median factor per category x manufacturer at each quantity (pairs included in averages only)."""
    rows = []
    for pr in pairs:
        if not pr.included:
            continue
        for r in pair_curve(pr, qtys).itertuples():
            if pd.notna(r.Factor):
                rows.append({"Category": pr.category_label, "Manufacturer": pr.manufacturer,
                             "Quantity": int(r.Quantity), "Factor": float(r.Factor)})
    if not rows:
        return pd.DataFrame(columns=["Category", "Manufacturer", "Quantity", "Median factor", "Pairs"])
    df = pd.DataFrame(rows)
    return (df.groupby(["Category", "Manufacturer", "Quantity"])["Factor"]
            .agg(["median", "count"]).reset_index()
            .rename(columns={"median": "Median factor", "count": "Pairs"}))
