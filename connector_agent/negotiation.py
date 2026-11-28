"""Negotiation pack: evidence-backed target prices for purchasing.

For every pair included in the averages (confidence at or above the minimum):
  * equivalent part is cheaper  -> ask the baseline supplier to meet the equivalent's price (target = that price);
  * baseline is already cheaper -> no price request; the baseline is the competitive reference.
A baseline part analysed in several categories appears once (its best-evidenced request).
Savings are (baseline - target) x target quantity. Supply risk of the alternative is shown, because leverage
from a high-risk alternative is weaker. No price is estimated: both prices are listed Digi-Key prices.
"""
from __future__ import annotations

import pandas as pd

from .risk import assess, cell_sources


def pack(res) -> pd.DataFrame:
    rows = []
    q = res.config.target_qty
    for pr in res.pairs:
        if not pr.included or pr.factor is None:
            continue
        bp, cp = pr.baseline_price, pr.comparison_price
        risk = assess(pr.comparison, q, cell_sources(res.pairs, pr.category, pr.pins))
        cheaper = cp.unit_price < bp.unit_price
        saving = (bp.unit_price - cp.unit_price) * q if cheaper else 0.0
        if cheaper:
            ask = (f"Ask {res.config.baseline} to price {pr.baseline.mpn} at or below {cp.unit_price:.4f} "
                   f"{cp.currency}: {pr.manufacturer} {pr.comparison.mpn} is a {pr.match.confidence.value.lower()}"
                   f"-confidence equivalent ({pr.match.score_pct:.0f}% match) listed {(1 - pr.factor) * 100:.1f}% lower.")
        else:
            ask = (f"No request: {res.config.baseline} {pr.baseline.mpn} is already {(pr.factor - 1) * 100:.1f}% "
                   f"below the {pr.manufacturer} equivalent.")
        rows.append({
            "Category": pr.category_label, "Pins": pr.pins, "Supplier": res.config.baseline,
            "Part": pr.baseline.mpn, "Current price (USD)": round(bp.unit_price, 5),
            "Target price (USD)": round(cp.unit_price if cheaper else bp.unit_price, 5),
            "Reduction %": round((1 - pr.factor) * 100, 1) if cheaper else 0.0,
            f"Savings at {q:,} units (USD)": round(saving, 2),
            "Evidence part": f"{pr.manufacturer} {pr.comparison.mpn}",
            "Match %": round(pr.match.score_pct, 1), "Confidence": pr.match.confidence.value,
            "Alternative risk": risk.label if risk else "—",
            "Leverage": ("Strong" if cheaper and pr.match.confidence.value == "High" and risk and risk.level == "Low"
                         else "Moderate" if cheaper and (not risk or risk.level != "High")
                         else "Weak" if cheaper else "None (baseline already lower)"),
            "Talking point": ask,
            "Baseline Digi-Key link": pr.baseline.product_url,
            "Evidence Digi-Key link": pr.comparison.product_url,
            "Evidence datasheet": pr.comparison.datasheet_url,
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        col = f"Savings at {q:,} units (USD)"
        df = df.sort_values([col, "Match %"], ascending=[False, False])
        # One request per baseline part: a part analysed in several categories is counted once.
        cats = df.groupby("Part")["Category"].agg(lambda c: " / ".join(dict.fromkeys(c)))
        df = df.drop_duplicates("Part", keep="first").copy()
        df["Category"] = df["Part"].map(cats)
        df = df.reset_index(drop=True)
    return df


def summary(res, df: pd.DataFrame) -> dict:
    q = res.config.target_qty
    col = f"Savings at {q:,} units (USD)"
    if df.empty:
        return {"opportunities": 0, "savings": 0.0, "lines": 0}
    opp = df[df["Reduction %"] > 0]
    return {"opportunities": int(len(opp)), "savings": float(opp[col].sum()), "lines": int(len(df)),
            "strong": int((opp["Leverage"] == "Strong").sum())}


def email_text(res, df: pd.DataFrame) -> str:
    """Plain-text brief a buyer can paste into a supplier e-mail or meeting notes."""
    q = res.config.target_qty
    s = summary(res, df)
    lines = [f"Price review: {res.config.baseline} connectors at {q:,} units ({res.currency})", "",
             f"We benchmarked {s['lines']} {res.config.baseline} part(s) against specification-matched equivalents listed on "
             f"Digi-Key. {s['opportunities']} part(s) have a lower-priced equivalent; matching those prices would "
             f"reduce spend by {s['savings']:,.2f} {res.currency} per {q:,} connectors of each part.", ""]
    for d in df[df["Reduction %"] > 0].to_dict("records"):
        lines.append(f"- {d['Part']} ({d['Category']}, {d['Pins']} pins): current {d['Current price (USD)']:.4f}, "
                     f"requested {d['Target price (USD)']:.4f} (-{d['Reduction %']:.1f}%). "
                     f"Reference: {d['Evidence part']}, {d['Match %']:.0f}% specification match.")
    lines += ["", "Prices are Digi-Key list prices at the break closest to the stated quantity. "
                  "Specification evidence is available on request."]
    return "\n".join(lines)
