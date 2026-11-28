"""Specification matching: field tiers, comparators, scoring and confidence."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from . import units
from .categories import APP_B2B, APP_FPC, application_set
from .models import (
    TIER_WEIGHT,
    Confidence,
    FieldComparison,
    MatchResult,
    Part,
    SpecValue,
    Status,
    Tier,
)
from .normalize import mapped_parameter_names

Comparator = Callable[[object, object], tuple[Status, str]]


# --------------------------------------------------------------------------- comparators
def eq(a, b) -> tuple[Status, str]:
    if isinstance(a, str) and isinstance(b, str):
        return (Status.MATCH, "") if a.strip().lower() == b.strip().lower() else (Status.CONFLICT, "")
    return (Status.MATCH, "") if a == b else (Status.CONFLICT, "")


def eq_num(tol: float) -> Comparator:
    def cmp(a, b):
        return (Status.MATCH, "") if abs(float(a) - float(b)) <= tol else (Status.CONFLICT, f"{a} vs {b}")

    return cmp


def range_cover(unit: str) -> Comparator:
    """Comparison range covering the baseline range is a match; partial overlap is partial."""

    def cmp(a, b):
        (alo, ahi), (blo, bhi) = a, b
        if (alo, ahi) == (blo, bhi):
            return Status.MATCH, ""
        if blo <= alo and bhi >= ahi:
            return Status.MATCH, f"comparison range is wider ({blo:g} to {bhi:g} {unit})"
        if bhi < alo or blo > ahi:
            return Status.CONFLICT, "ranges do not overlap"
        return Status.PARTIAL, f"comparison covers only part of the baseline range ({blo:g} to {bhi:g} {unit})"

    return cmp


def app_cmp(a, b):
    """Applications are sets ('Board-to-Board / Wire-to-Board'). Identical -> match; a shared
    application -> match with the difference disclosed; nothing shared -> conflict."""
    sa, sb = application_set(a), application_set(b)
    if sa == sb:
        return Status.MATCH, ""
    if sa & sb:
        return Status.MATCH, f"both serve {', '.join(sorted(sa & sb))}; listings differ ({a} vs {b})"
    return Status.CONFLICT, ""


def thickness_cmp(a, b):
    """Cable thickness as a value or a (min, max) range in mm."""
    ra = a if isinstance(a, tuple) else (a, a)
    rb = b if isinstance(b, tuple) else (b, b)
    if abs(ra[0] - rb[0]) <= 0.01 and abs(ra[1] - rb[1]) <= 0.01:
        return Status.MATCH, ""
    if rb[0] <= ra[0] + 0.01 and rb[1] >= ra[1] - 0.01:
        return Status.MATCH, "comparison accepts the baseline's cable thickness (wider range)"
    return Status.CONFLICT, ""


def awg_cover(a, b):
    status, note = range_cover("AWG")(a, b)
    return status, note


def rating_ge(unit: str) -> Comparator:
    def cmp(a, b):
        a, b = float(a), float(b)
        if a <= 0:
            return (Status.MATCH, "") if b == a else (Status.PARTIAL, "")
        ratio = b / a
        if abs(ratio - 1) <= 0.02:
            return Status.MATCH, ""
        if ratio > 1:
            note = f"comparison rated higher ({b:g} {unit} vs {a:g} {unit})"
            return (Status.MATCH, note) if ratio <= 1.5 else (Status.PARTIAL, note + "; may be over-specified")
        if ratio >= 0.8:
            return Status.PARTIAL, f"comparison rated lower ({b:g} {unit} vs {a:g} {unit})"
        return Status.CONFLICT, f"comparison rated much lower ({b:g} {unit} vs {a:g} {unit})"

    return cmp


def ip_cmp(a, b):
    if a == b:
        return Status.MATCH, ""
    ra, rb = units.ip_rank(a), units.ip_rank(b)
    if rb >= ra:
        return Status.MATCH, f"comparison rating {b} meets or exceeds {a}"
    return Status.PARTIAL, f"comparison rating {b} is below {a}"


# --------------------------------------------------------------------------- field registry
@dataclass(frozen=True)
class FieldDef:
    key: str
    label: str
    tier: Tier
    compare: Comparator
    applies: Optional[Callable[[Part, Part, str], bool]] = None


def _multi_row(a: Part, b: Part, _cat: str) -> bool:
    ra, rb = a.value("rows"), b.value("rows")
    return (ra or 1) > 1 or (rb or 1) > 1


def _only(*apps):
    def check(a: Part, b: Part, cat: str) -> bool:
        return (a.value("application") in apps) or (b.value("application") in apps) or (
            cat == "fpc_ffc" and APP_FPC in apps
        ) or (cat == "board_to_board" and APP_B2B in apps)

    return check


def _not_board_only(a: Part, b: Part, cat: str) -> bool:
    if cat in ("fpc_ffc", "board_to_board"):
        return False
    return a.value("application") not in (APP_FPC, APP_B2B) and b.value("application") not in (APP_FPC, APP_B2B)


def _pcb_mounted(a: Part, b: Part, _cat: str) -> bool:
    free = "Free Hanging (In-Line)"
    return not (a.value("mounting") == free and b.value("mounting") == free)


FIELDS: list[FieldDef] = [
    # Must-match: physical fit and connection method
    FieldDef("positions", "Number of positions", Tier.MUST, eq_num(0)),
    FieldDef("rows", "Number of rows", Tier.MUST, eq_num(0)),
    FieldDef("application", "Connector application", Tier.MUST, app_cmp),
    FieldDef("connector_type", "Connector type", Tier.MUST, eq),
    FieldDef("contact_gender", "Contact gender", Tier.MUST, eq),
    FieldDef("mounting", "Mounting style", Tier.MUST, eq),
    FieldDef("orientation", "Orientation / PCB placement", Tier.MUST, eq, _pcb_mounted),
    FieldDef("termination", "Termination style", Tier.MUST, eq),
    FieldDef("pitch", "Pitch", Tier.MUST, eq_num(0.02)),
    FieldDef("row_spacing", "Row spacing", Tier.MUST, eq_num(0.02), _multi_row),
    FieldDef("contact_side", "Contact side (FPC/FFC)", Tier.MUST, eq, _only(APP_FPC)),
    FieldDef("cable_thickness", "Cable thickness (FPC/FFC)", Tier.MUST, thickness_cmp, _only(APP_FPC)),
    FieldDef("stacking_height", "Mated stacking height", Tier.MUST, eq_num(0.05), _only(APP_B2B)),
    # Important: match whenever available
    FieldDef("mating_style", "Mating style", Tier.IMPORTANT, eq),
    FieldDef("sealed", "Sealed construction", Tier.IMPORTANT, eq),
    FieldDef("ip_rating", "Ingress protection", Tier.IMPORTANT, ip_cmp),
    FieldDef("locking", "Locking mechanism", Tier.IMPORTANT, eq),
    FieldDef("keying", "Keying / polarization", Tier.IMPORTANT, eq),
    FieldDef("positions_loaded", "Populated positions", Tier.IMPORTANT, eq_num(0)),
    FieldDef("wire_gauge", "Wire gauge range", Tier.IMPORTANT, awg_cover, _not_board_only),
    FieldDef("contact_size", "Contact size", Tier.IMPORTANT, lambda a, b: eq_num(0.01)(a, b)
             if isinstance(a, float) and isinstance(b, float) else eq(a, b), _not_board_only),
    FieldDef("current", "Current rating", Tier.IMPORTANT, rating_ge("A")),
    FieldDef("voltage", "Voltage rating", Tier.IMPORTANT, rating_ge("V")),
    FieldDef("temperature", "Operating temperature", Tier.IMPORTANT, range_cover("°C")),
    FieldDef("uv", "UV rating", Tier.IMPORTANT, eq),
    FieldDef("ffc_type", "Flat flex type", Tier.IMPORTANT, eq, _only(APP_FPC)),
    FieldDef("shrouding", "Shrouding", Tier.IMPORTANT, eq),
    FieldDef("height_above_board", "Height above board", Tier.IMPORTANT, eq_num(0.1), _only(APP_FPC, APP_B2B)),
    # Secondary: may differ with a disclosed note
    FieldDef("secondary_lock", "Secondary lock (TPA/CPA)", Tier.SECONDARY, eq),
    FieldDef("housing_material", "Housing material", Tier.SECONDARY, eq),
    FieldDef("contact_material", "Contact material", Tier.SECONDARY, eq),
    FieldDef("contact_finish", "Contact finish", Tier.SECONDARY, eq),
    FieldDef("flammability", "Flammability rating", Tier.SECONDARY, eq),
    FieldDef("color", "Color", Tier.SECONDARY, eq),
    FieldDef("usage", "Connector usage", Tier.SECONDARY, eq),
]

# Fields whose absence in both listings is reported but not scored (rarely listed).
OPTIONAL_WHEN_BOTH_MISSING = {
    "uv", "secondary_lock", "positions_loaded", "shrouding", "ip_rating", "keying", "usage",
    "flammability", "color", "contact_finish", "housing_material", "contact_material",
    "height_above_board", "ffc_type", "contact_size",
}

# Must-match fields that some categories do not define (e.g. FPC/FFC listings carry no
# row count, connector type or contact gender). When neither listing has them in such a
# category they are reported as not applicable rather than Unknown.
NOT_DEFINED_FOR = {
    "fpc_ffc": {"rows", "connector_type", "contact_gender"},
}

UNSCORED = {"mating_style"}

STATUS_SCORE = {Status.MATCH: 1.0, Status.PARTIAL: 0.5, Status.CONFLICT: 0.0, Status.UNKNOWN: 0.0}
INFERRED_MATCH_SCORE = 0.75
# Secondary characteristics (materials, colour, ...) may differ when disclosed, so a
# secondary conflict costs half its weight instead of all of it.
SECONDARY_CONFLICT_SCORE = 0.5


# --------------------------------------------------------------------------- comparison
def _compare_field(fd: FieldDef, a: Part, b: Part, cat: str) -> Optional[FieldComparison]:
    if fd.applies and not fd.applies(a, b, cat):
        return None
    sa, sb = a.spec(fd.key), b.spec(fd.key)
    if sa is None and sb is None:
        if fd.key in NOT_DEFINED_FOR.get(cat, set()):
            return FieldComparison(fd.key, fd.label, fd.tier, None, None, Status.NOT_APPLICABLE,
                                   "Not defined for this connector category")
        if fd.key in OPTIONAL_WHEN_BOTH_MISSING:
            return FieldComparison(fd.key, fd.label, fd.tier, None, None, Status.NOT_APPLICABLE,
                                   "Not listed for either part (not scored)")
        return FieldComparison(fd.key, fd.label, fd.tier, None, None, Status.UNKNOWN,
                               "Not listed for either part")
    if sa is None or sb is None:
        missing = "baseline" if sa is None else "comparison"
        return FieldComparison(fd.key, fd.label, fd.tier, sa, sb, Status.UNKNOWN, f"Not listed for {missing} part")
    status, note = fd.compare(sa.value, sb.value)
    if fd.tier == Tier.MUST and status == Status.PARTIAL:
        status = Status.CONFLICT
    return FieldComparison(fd.key, fd.label, fd.tier, sa, sb, status, note)


def _generic_fields(a: Part, b: Part) -> list[FieldComparison]:
    """Compare remaining Digi-Key parameters listed for both parts (secondary)."""
    skip = mapped_parameter_names()
    out = []
    a_params = {k.lower(): (k, v) for k, v in a.raw_parameters.items()}
    b_params = {k.lower(): (k, v) for k, v in b.raw_parameters.items()}
    for low, (name, va) in sorted(a_params.items()):
        if low in skip or low not in b_params:
            continue
        vb = b_params[low][1]
        if units.is_missing(va) or units.is_missing(vb):
            continue
        sa = SpecValue(va, va.lower(), f'Digi-Key listing: "{name}"', a.product_url)
        sb = SpecValue(vb, vb.lower(), f'Digi-Key listing: "{name}"', b.product_url)
        status = Status.MATCH if va.strip().lower() == vb.strip().lower() else Status.CONFLICT
        out.append(FieldComparison(f"param:{low}", name, Tier.SECONDARY, sa, sb, status, "Additional listed parameter"))
    return out


def compare_parts(a: Part, b: Part, category: str) -> MatchResult:
    fields: list[FieldComparison] = []
    for fd in FIELDS:
        fc = _compare_field(fd, a, b, category)
        if fc is not None:
            fields.append(fc)
    fields.extend(_generic_fields(a, b))

    # Mating style is shown for review but not scored: its parts (type, mounting, lock) are already scored.
    scored = [f for f in fields if f.status != Status.NOT_APPLICABLE and f.key not in UNSCORED]
    total_w = sum(TIER_WEIGHT[f.tier] for f in scored)
    got_w = 0.0
    for f in scored:
        s = STATUS_SCORE[f.status]
        if f.status == Status.MATCH and f.inferred:
            s = INFERRED_MATCH_SCORE
        elif f.status == Status.CONFLICT and f.tier == Tier.SECONDARY:
            s = SECONDARY_CONFLICT_SCORE
        got_w += TIER_WEIGHT[f.tier] * s
    score = round(100.0 * got_w / total_w, 1) if total_w else 0.0

    counts = {
        "match": sum(f.status == Status.MATCH for f in scored),
        "partial": sum(f.status == Status.PARTIAL for f in scored),
        "conflict": sum(f.status == Status.CONFLICT for f in scored),
        "unknown": sum(f.status == Status.UNKNOWN for f in scored),
        "inferred": sum(f.status == Status.MATCH and f.inferred for f in scored),
        "compared": len(scored),
    }

    must = [f for f in scored if f.tier == Tier.MUST]
    must_conflicts = [f for f in must if f.status == Status.CONFLICT]
    rejection = [
        f"{f.label}: {f.baseline.display() if f.baseline else '?'} vs {f.comparison.display() if f.comparison else '?'}"
        for f in must_conflicts
    ]
    if must_conflicts:
        return MatchResult(fields, score, Confidence.REJECTED, True, rejection, counts,
                           "Rejected: must-match characteristic conflicts")

    must_unknown = sum(f.status == Status.UNKNOWN for f in must)
    must_inferred = sum(f.status == Status.MATCH and f.inferred for f in must)
    imp_conflicts = sum(f.status == Status.CONFLICT for f in scored if f.tier == Tier.IMPORTANT)

    if must_unknown == 0 and must_inferred <= 1 and imp_conflicts == 0 and score >= 85:
        conf, why = Confidence.HIGH, "All must-match fields confirmed; no important conflicts; score ≥ 85%"
    elif must_unknown <= 1 and imp_conflicts <= 1 and score >= 65:
        reasons = []
        if must_unknown:
            reasons.append(f"{must_unknown} must-match field unknown")
        if must_inferred > 1:
            reasons.append(f"{must_inferred} must-match fields inferred")
        if imp_conflicts:
            reasons.append(f"{imp_conflicts} important field conflicts")
        if score < 85:
            reasons.append(f"score {score:.0f}% < 85%")
        conf, why = Confidence.MEDIUM, "; ".join(reasons) or "Score between 65% and 85%"
    else:
        reasons = []
        if must_unknown > 1:
            reasons.append(f"{must_unknown} must-match fields unknown")
        if imp_conflicts > 1:
            reasons.append(f"{imp_conflicts} important field conflicts")
        if score < 65:
            reasons.append(f"score {score:.0f}% < 65%")
        conf, why = Confidence.LOW, "; ".join(reasons) or "Insufficient confirmed data"
    # Sealed vs unsealed construction is a different product class: keep the pair visible but
    # never let it reach the averages.
    if any(f.key == "sealed" and f.status == Status.CONFLICT for f in scored) and conf != Confidence.LOW:
        conf, why = Confidence.LOW, "Sealed vs unsealed construction differs (capped at Low)"
    return MatchResult(fields, score, conf, False, [], counts, why)
