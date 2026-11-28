"""Parsers that turn listing text into comparable values.

Every parser returns ``None`` when it cannot read a value with certainty, so the
caller marks the field Unknown instead of guessing.
"""
from __future__ import annotations

import re
from typing import Optional

MISSING_TOKENS = {"", "-", "--", "—", "n/a", "na", "none", "unknown", "*", "not applicable"}


def clean(text) -> str:
    if text is None:
        return ""
    return (
        str(text)
        .replace("−", "-")  # unicode minus
        .replace("–", "-")
        .replace(" ", " ")
        .strip()
    )


def is_missing(text) -> bool:
    return clean(text).lower() in MISSING_TOKENS


_NUM = r"(\d+(?:\.\d+)?|\.\d+)"
_MM = re.compile(_NUM + r"\s*mm\b", re.I)
_INCH = re.compile(_NUM + r"\s*(?:\"|''|in\b|inch)", re.I)


def parse_length_mm(text) -> Optional[float]:
    """'0.100" (2.54mm)' -> 2.54, '3.00mm' -> 3.0, '0.156"' -> 3.962."""
    t = clean(text)
    if is_missing(t):
        return None
    m = _MM.search(t)
    if m:
        return round(float(m.group(1)), 3)
    m = _INCH.search(t)
    if m:
        return round(float(m.group(1)) * 25.4, 3)
    return None


def parse_int(text) -> Optional[int]:
    t = clean(text)
    if is_missing(t):
        return None
    m = re.search(r"\d+", t)
    return int(m.group(0)) if m else None


_TEMP = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*°?\s*C\s*(?:~|to|\.\.|-)\s*\+?(-?\d+(?:\.\d+)?)\s*°?\s*C", re.I
)


def parse_temp_range(text) -> Optional[tuple[float, float]]:
    """'-40°C ~ 125°C' -> (-40.0, 125.0)."""
    t = clean(text)
    if is_missing(t):
        return None
    m = _TEMP.search(t)
    if not m:
        return None
    lo, hi = float(m.group(1)), float(m.group(2))
    return (min(lo, hi), max(lo, hi))


def parse_current_a(text) -> Optional[float]:
    t = clean(text)
    if is_missing(t):
        return None
    m = re.search(_NUM + r"\s*(mA|A)\b", t)
    if not m:
        m2 = re.fullmatch(_NUM, t)
        return float(m2.group(1)) if m2 else None
    val = float(m.group(1))
    return val / 1000.0 if m.group(2) == "mA" else val


def parse_voltage_v(text) -> Optional[float]:
    t = clean(text)
    if is_missing(t):
        return None
    m = re.search(_NUM + r"\s*(kV|V)", t)
    if not m:
        return None
    val = float(m.group(1))
    return val * 1000.0 if m.group(2) == "kV" else val


def parse_awg_range(text) -> Optional[tuple[int, int]]:
    """'20-24 AWG' -> (20, 24); '22 AWG' -> (22, 22). Lower AWG = thicker wire."""
    t = clean(text)
    if is_missing(t):
        return None
    m = re.search(r"(\d+)\s*(?:-|~|to)\s*(\d+)\s*AWG", t, re.I)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return (min(a, b), max(a, b))
    nums = [int(n) for n in re.findall(r"(\d+)\s*AWG", t, re.I)]
    if nums:
        return (min(nums), max(nums))
    return None


_IP = re.compile(r"IP\s?([0-6X])(K?)([0-9X])(K?)", re.I)


def parse_ip_codes(text) -> list[str]:
    """'IP67 - Dust Tight, Waterproof' -> ['IP67']; 'IP6K9K, IP67' -> ['IP6K9K','IP67']."""
    t = clean(text)
    if is_missing(t):
        return []
    return ["IP" + "".join(g).upper() for g in _IP.findall(t)]


def ip_water_level(code: str) -> Optional[int]:
    m = _IP.match(code)
    if not m or m.group(3).upper() == "X":
        return None
    return int(m.group(3))


def ip_rank(code: str) -> tuple[int, int]:
    m = _IP.match(code)
    if not m:
        return (-1, -1)
    solid = -1 if m.group(1).upper() == "X" else int(m.group(1))
    water = -1 if m.group(3).upper() == "X" else int(m.group(3))
    return (solid, water)
