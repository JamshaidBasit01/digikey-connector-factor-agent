"""Supply risk score per part, shown next to every factor.

Score 0-100 from four listed facts (each driver is reported, nothing is hidden):
  * lifecycle status (Active, Not For New Designs, Last Time Buy, Obsolete, Discontinued at Digi-Key)
  * Digi-Key stock against the quantity needed
  * manufacturer lead time (when listed)
  * sources: how many manufacturers in this analysis offer a must-match equivalent
Levels: Low < 20, Medium < 45, High >= 45.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .models import Part

LIFECYCLE_POINTS = [
    ("obsolete", 60, "Obsolete"),
    ("last time buy", 45, "Last Time Buy"),
    ("not for new designs", 35, "Not For New Designs"),
    ("discontinued", 30, "Discontinued at Digi-Key"),
    ("end of life", 45, "End of life"),
]


@dataclass
class Risk:
    score: int
    level: str
    drivers: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.level} ({self.score})"


def assess(part: Optional[Part], need_qty: int, sources: Optional[int] = None) -> Optional[Risk]:
    if part is None:
        return None
    score, drivers = 0, []
    st = (part.status or "").lower()
    for key, pts, name in LIFECYCLE_POINTS:
        if key in st:
            score += pts
            drivers.append(f"Lifecycle: {name} (+{pts})")
            break
    else:
        if "active" not in st:
            score += 10
            drivers.append(f"Lifecycle: {part.status or 'not listed'} (+10)")
    stock = part.quantity_available
    if stock is None:
        score += 10
        drivers.append("Stock not listed (+10)")
    elif stock <= 0:
        score += 30
        drivers.append("No Digi-Key stock (+30)")
    elif stock < need_qty:
        score += 20
        drivers.append(f"Stock {stock:,} below the {need_qty:,} needed (+20)")
    elif stock < 3 * need_qty:
        score += 8
        drivers.append(f"Stock {stock:,} covers under 3x the {need_qty:,} needed (+8)")
    if part.lead_weeks is not None:
        if part.lead_weeks > 20:
            score += 15
            drivers.append(f"Lead time {part.lead_weeks:g} weeks (+15)")
        elif part.lead_weeks > 10:
            score += 8
            drivers.append(f"Lead time {part.lead_weeks:g} weeks (+8)")
    if sources is not None:
        if sources <= 1:
            score += 15
            drivers.append("Single source: no must-match equivalent from another manufacturer (+15)")
        elif sources == 2:
            score += 5
            drivers.append("Two sources only (+5)")
    score = min(score, 100)
    level = "Low" if score < 20 else "Medium" if score < 45 else "High"
    if not drivers:
        drivers.append("Active, in stock, multiple sources")
    return Risk(score, level, drivers)


def cell_sources(pairs, category: str, pins: int) -> int:
    """Manufacturers (baseline included) offering a must-match equivalent in one category x pin cell."""
    rows = [p for p in pairs if p.category == category and p.pins == pins]
    return 1 + sum(1 for p in rows if p.comparison is not None)


def pair_risks(res) -> list[dict]:
    out = []
    for pr in res.pairs:
        if pr.baseline is None:
            continue
        n = cell_sources(res.pairs, pr.category, pr.pins)
        br = assess(pr.baseline, res.config.target_qty, n)
        cr = assess(pr.comparison, res.config.target_qty, n)
        out.append({"pair": pr, "baseline": br, "comparison": cr})
    return out


def risk_table(res) -> list[dict]:
    rows = []
    for r in pair_risks(res):
        pr = r["pair"]
        br, cr = r["baseline"], r["comparison"]
        factor_txt = "—" if pr.factor is None else f"{pr.factor:.3f}"
        rows.append({
            "Category": pr.category_label, "Pins": pr.pins, "Manufacturer": pr.manufacturer,
            "Factor": None if pr.factor is None else round(pr.factor, 3),
            "Factor with risk": "—" if cr is None or pr.factor is None else f"{factor_txt} · {cr.level} risk",
            "Baseline part": pr.baseline.mpn, "Baseline risk": br.label,
            "Baseline risk drivers": "; ".join(br.drivers),
            "Comparison part": pr.comparison.mpn if pr.comparison else "—",
            "Comparison risk": cr.label if cr else "—",
            "Comparison risk drivers": "; ".join(cr.drivers) if cr else "—",
            "Comparison stock": pr.comparison.quantity_available if pr.comparison else None,
            "Comparison lead time (weeks)": pr.comparison.lead_weeks if pr.comparison else None,
        })
    return rows
