"""Price-break selection at the break closest to the target quantity."""
from __future__ import annotations

from typing import Optional

from .models import PriceBreak, PriceSelection

# Digi-Reel adds a one-time reeling fee that is not part of the listed unit price.
EXCLUDED_PACKAGING = ("digi-reel",)


def select_price(
    breaks: list[PriceBreak], target: int, currency: str
) -> tuple[Optional[PriceSelection], str]:
    """Return (selection, reason). Selection is None when no usable price is listed.

    Rules:
      * the listed break whose quantity is closest to ``target`` is used;
      * if two different break quantities are equally close, the lower one is used and flagged;
      * if only one break is listed, it is used;
      * the same break offered in several packaging types uses the lowest unit price (disclosed);
      * Digi-Reel breaks are ignored (reeling fee not included in unit price).
    """
    if not breaks:
        return None, "Price unavailable: no price breaks listed"
    usable = [
        b for b in breaks
        if b.quantity > 0 and b.unit_price is not None and b.unit_price > 0
        and not any(x in b.package.lower() for x in EXCLUDED_PACKAGING)
    ]
    if not usable:
        return None, "Price unavailable: no usable price breaks (only zero-priced or Digi-Reel)"

    best = min(abs(b.quantity - target) for b in usable)
    closest = [b for b in usable if abs(b.quantity - target) == best]
    qtys = sorted({b.quantity for b in closest})
    tie = len(qtys) > 1
    qty = qtys[0]
    at_qty = sorted((b for b in closest if b.quantity == qty), key=lambda b: (b.unit_price, b.package))
    chosen = at_qty[0]

    notes: list[str] = []
    distinct_qtys = sorted({b.quantity for b in usable})
    if len(distinct_qtys) == 1:
        notes.append(f"Only one price break listed ({qty:,})")
    if tie:
        notes.append(
            f"Tie: breaks {qtys[0]:,} and {qtys[1]:,} are equally close to {target:,}; lower quantity used"
        )
    if len(at_qty) > 1:
        others = ", ".join(f"{b.package} {b.unit_price:g}" for b in at_qty[1:])
        notes.append(f"Break {qty:,} offered in several packagings; lowest used ({chosen.package}); others: {others}")
    if qty != target:
        notes.append(f"Closest listed break to {target:,} is {qty:,}")
    return (
        PriceSelection(
            quantity=qty,
            unit_price=chosen.unit_price,
            package=chosen.package,
            digikey_pn=chosen.digikey_pn,
            currency=currency,
            tie=tie,
            notes=notes,
            all_breaks=sorted(usable, key=lambda b: (b.quantity, b.package)),
        ),
        "ok",
    )
