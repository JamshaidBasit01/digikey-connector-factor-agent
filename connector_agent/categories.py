"""Connector categories. Each category is analysed separately."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from .models import Part

APP_W2W = "Wire-to-Wire"
APP_W2B = "Wire-to-Board"
APP_B2B = "Board-to-Board"
APP_FPC = "FPC/FFC"
APP_SEP = " / "


def application_set(value) -> set[str]:
    """'Board-to-Board / Wire-to-Board' -> {'Board-to-Board', 'Wire-to-Board'}."""
    return set(str(value).split(APP_SEP)) if value else set()


@dataclass(frozen=True)
class CategoryDef:
    key: str
    label: str
    description: str
    search_terms: tuple[str, ...]  # '{n}' is replaced with the pin count
    membership: Callable[[Part], tuple[Optional[bool], str]] = field(compare=False)


def _harness_connector(part: Part) -> tuple[bool, str]:
    """Sealed/unsealed analyses cover rectangular wire/board connectors only."""
    if APP_FPC in application_set(part.value("application")):
        return False, "FPC/FFC connectors are analysed in their own category"
    if part.value("application") is None and not any("rectangular" in c.lower() for c in part.category_path):
        return False, "not a rectangular wire/board connector (" + " / ".join(part.category_path[-1:]) + ")"
    return True, ""


def _sealed(part: Part):
    ok, why = _harness_connector(part)
    if not ok:
        return False, why
    s = part.spec("sealed")
    if s is None:
        return None, "sealing not listed"
    return (s.value is True), f"sealed = {s.display()}"


def _unsealed(part: Part):
    ok, why = _harness_connector(part)
    if not ok:
        return False, why
    s = part.spec("sealed")
    if s is None:
        return None, "sealing not listed"
    return (s.value is False), f"sealed = {s.display()}"


def _app(target: str):
    def check(part: Part):
        s = part.spec("application")
        if s is None:
            return None, "connector application (wire-to-board, etc.) not listed"
        return (target in application_set(s.value)), f"application = {s.display()}"

    return check


CATEGORIES: dict[str, CategoryDef] = {
    c.key: c
    for c in [
        CategoryDef(
            "sealed",
            "Sealed",
            "Rectangular connectors with a stated ingress rating or sealing feature.",
            ("{n} position sealed connector", "{n} pos sealed connector housing"),
            _sealed,
        ),
        CategoryDef(
            "unsealed",
            "Unsealed",
            "Rectangular connectors with no ingress rating or sealing feature listed.",
            ("{n} position connector housing", "{n} position connector header"),
            _unsealed,
        ),
        CategoryDef(
            "fpc_ffc",
            "FPC/FFC",
            "Flat flexible cable / flexible printed circuit connectors.",
            ("{n} position FFC FPC connector",),
            _app(APP_FPC),
        ),
        CategoryDef(
            "wire_to_wire",
            "Wire-to-wire",
            "Free-hanging cable-to-cable connectors.",
            ("{n} position wire to wire plug housing", "{n} position wire to wire receptacle housing"),
            _app(APP_W2W),
        ),
        CategoryDef(
            "wire_to_board",
            "Wire-to-board",
            "Cable-to-PCB connectors (housings and mating headers).",
            ("{n} position wire to board connector", "{n} position board to cable header"),
            _app(APP_W2B),
        ),
        CategoryDef(
            "board_to_board",
            "Board-to-board",
            "PCB-to-PCB connectors.",
            ("{n} position board to board connector",),
            _app(APP_B2B),
        ),
    ]
}
