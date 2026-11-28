"""Price DNA and fair price: an explainable price model fitted on every eligible part the agent evaluated.

log(unit price at the target break) = b0 + sum(b_i * feature_i)   (ridge-regularised least squares)

Features are listed characteristics only (manufacturer, sealing, application, rows, positions, pitch, contact
plating, mounting). Each effect is reported as a percentage with a bootstrap 90% interval, and only effects whose
interval excludes zero are called "reliable". Effects are associations in this dataset, not causes.

Fair price = the model's price for a part with the same characteristics. A part is flagged "above fair price"
when it is further above it than the model's typical error (at least 15%). Fits need at least 40 priced parts; otherwise nothing is reported.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from .categories import CATEGORIES
from .models import Part
from .pricing import select_price

MIN_PARTS = 40
FAIR_BAND = 0.15
RIDGE = 0.5
BOOT = 150


@dataclass
class Effect:
    feature: str
    effect_pct: float
    low_pct: float
    high_pct: float
    parts_with: int
    reliable: bool

    @property
    def text(self) -> str:
        sign = "+" if self.effect_pct >= 0 else ""
        return f"{self.feature}: {sign}{self.effect_pct:.0f}% (90% interval {self.low_pct:+.0f}% to {self.high_pct:+.0f}%)"


@dataclass
class PriceModel:
    n_parts: int
    r2: float
    effects: list[Effect] = field(default_factory=list)
    fair: pd.DataFrame = field(default_factory=pd.DataFrame)
    note: str = ""
    columns: list[str] = field(default_factory=list)
    coef: Optional[np.ndarray] = None
    baseline_name: str = ""
    band: float = FAIR_BAND

    def fair_price(self, part: Part, manufacturer_label: str, target_qty: int) -> Optional[float]:
        if self.coef is None:
            return None
        row = _features(part, manufacturer_label, self.baseline_name)
        x = np.array([1.0] + [row.get(c, 0.0) for c in self.columns])
        return float(math.exp(x @ self.coef))


def _finish(part: Part) -> str:
    v = str(part.value("contact_finish") or "").lower()
    return "gold" if "gold" in v else "tin" if "tin" in v else ""


def _features(part: Part, mfr_label: str, baseline: str) -> dict[str, float]:
    f: dict[str, float] = {}
    if mfr_label != baseline:
        f[f"Manufacturer: {mfr_label} (vs {baseline})"] = 1.0
    if part.value("sealed") is True:
        f["Sealed"] = 1.0
    app = str(part.value("application") or "")
    for key, label in (("FPC", "FPC/FFC application"), ("Board-to-Board", "Board-to-board application"),
                       ("Wire-to-Wire", "Wire-to-wire application")):
        if key.lower() in app.lower() and "/" not in app:
            f[label] = 1.0
    rows = part.value("rows")
    if isinstance(rows, (int, float)) and rows > 1:
        f["Two or more rows"] = 1.0
    pos = part.value("positions")
    if isinstance(pos, (int, float)) and pos > 0:
        f["Positions (per doubling)"] = math.log2(pos)
    pitch = part.value("pitch")
    if isinstance(pitch, (int, float)) and pitch > 0:
        f["Pitch (per doubling)"] = math.log2(pitch)
    if _finish(part) == "gold":
        f["Gold contact plating"] = 1.0
    mnt = str(part.value("mounting") or "").lower()
    if "panel" in mnt:
        f["Panel mount"] = 1.0
    elif "surface" in mnt:
        f["Surface mount"] = 1.0
    return f


def _dataset(res) -> tuple[list[tuple[Part, str, float]], str]:
    seen: set[tuple[str, str]] = set()
    rows = []
    for _cat, _pins, _role, label, part in res.catalog:
        k = (part.manufacturer, part.mpn)
        if k in seen:
            continue
        seen.add(k)
        sel, _ = select_price(part.price_breaks, res.config.target_qty, part.currency)
        if sel is not None and sel.unit_price > 0:
            rows.append((part, label, sel.unit_price))
    return rows, res.config.baseline


def _solve(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    reg = RIDGE * np.eye(X.shape[1])
    reg[0, 0] = 0.0  # intercept not penalised
    return np.linalg.solve(X.T @ X + reg, X.T @ y)


def fit(res) -> PriceModel:
    data, baseline = _dataset(res)
    if len(data) < MIN_PARTS:
        return PriceModel(len(data), float("nan"),
                          note=f"Needs at least {MIN_PARTS} priced parts; this run evaluated {len(data)}.")
    feats = [_features(p, lab, baseline) for p, lab, _ in data]
    cols = sorted({k for f in feats for k in f})
    cols = [c for c in cols if sum(1 for f in feats if f.get(c)) >= 5]  # need support in the data
    X = np.array([[1.0] + [f.get(c, 0.0) for c in cols] for f in feats])
    y = np.log(np.array([pr for _, _, pr in data]))
    coef = _solve(X, y)
    pred = X @ coef
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum()) or 1.0
    r2 = 1 - ss_res / ss_tot

    rng = np.random.default_rng(7)
    boots = []
    for _ in range(BOOT):
        idx = rng.integers(0, len(y), len(y))
        try:
            boots.append(_solve(X[idx], y[idx]))
        except np.linalg.LinAlgError:
            continue
    B = np.array(boots) if boots else coef[None, :]
    effects = []
    for i, c in enumerate(cols, start=1):
        lo, hi = np.percentile(B[:, i], [5, 95])
        to_pct = lambda b: (math.exp(b) - 1) * 100
        effects.append(Effect(c, to_pct(coef[i]), to_pct(lo), to_pct(hi),
                              sum(1 for f in feats if f.get(c)), bool(lo > 0 or hi < 0)))
    effects.sort(key=lambda e: (-e.reliable, -abs(e.effect_pct)))

    sd = float(np.std(y - pred))
    band = max(FAIR_BAND, math.exp(sd) - 1)  # flag only beyond the model's typical error
    fair_rows = []
    for (part, lab, price), p in zip(data, pred):
        fair_p = math.exp(p)
        ratio = price / fair_p
        fair_rows.append({
            "Manufacturer": lab, "Part": part.mpn, "Description": part.description,
            "Unit price (USD)": round(price, 4), "Fair price (USD)": round(fair_p, 4),
            "vs fair price": f"{(ratio - 1) * 100:+.0f}%",
            "Assessment": ("Above fair price" if ratio >= 1 + band else
                           "Below fair price" if ratio <= 1 / (1 + band) else "Within fair range"),
            "Digi-Key link": part.product_url,
            "_ratio": ratio,
        })
    fair = pd.DataFrame(fair_rows).sort_values("_ratio", ascending=False).drop(columns="_ratio")
    note = (f"Fitted on {len(data)} priced parts at the break closest to {res.config.target_qty:,}; "
            f"explains {r2 * 100:.0f}% of the price variation (R²). Housing prices only; effects are associations "
            "in this dataset, not causes. "
            f"Parts are flagged when more than {band * 100:.0f}% away from their fair price (the model's typical error).")
    return PriceModel(len(data), r2, effects, fair, note, cols, coef, baseline, band)


def categories_label(keys: list[str]) -> str:
    return ", ".join(CATEGORIES[k].label for k in keys if k in CATEGORIES)
