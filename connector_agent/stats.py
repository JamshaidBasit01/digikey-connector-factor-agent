"""Summary statistics and the optional exploratory pin-count trend."""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Optional

MIN_POINTS_FOR_TREND = 4


@dataclass
class FactorSummary:
    n: int
    mean: Optional[float]
    median: Optional[float]
    minimum: Optional[float]
    maximum: Optional[float]
    stdev: Optional[float]


def summarize(values: list[float]) -> FactorSummary:
    if not values:
        return FactorSummary(0, None, None, None, None, None)
    return FactorSummary(
        n=len(values),
        mean=statistics.fmean(values),
        median=statistics.median(values),
        minimum=min(values),
        maximum=max(values),
        stdev=statistics.stdev(values) if len(values) > 1 else None,
    )


@dataclass
class Trend:
    slope: float
    intercept: float
    r_squared: Optional[float]  # None when the factor is constant (R² undefined)
    points: list[tuple[int, float]]

    def formula(self) -> str:
        sign = "+" if self.intercept >= 0 else "−"
        return f"factor ≈ {self.slope:.4f} × pins {sign} {abs(self.intercept):.4f}"


def exploratory_trend(points: list[tuple[int, float]]) -> tuple[Optional[Trend], str]:
    """Least-squares line through (pins, factor). Only for >= MIN_POINTS_FOR_TREND points."""
    if len(points) < MIN_POINTS_FOR_TREND:
        return None, (
            f"Not enough valid pin counts for a trend ({len(points)} < {MIN_POINTS_FOR_TREND}); "
            "no formula is claimed."
        )
    xs = [float(p) for p, _ in points]
    ys = [f for _, f in points]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None, "All points share one pin count; no trend can be fitted."
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    if ss_tot < 1e-9:
        return (Trend(0.0, my, None, sorted(points)),
                f"Factor is constant ({my:.3f}) across the {len(points)} valid pin counts; no pin-count dependence.")
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot
    strength = "strong" if r2 >= 0.8 else "moderate" if r2 >= 0.5 else "weak"
    return (Trend(slope, intercept, r2, sorted(points)),
            f"Exploratory only ({len(points)} points, {strength} linear fit R² = {r2:.2f}); not a reliable formula.")
