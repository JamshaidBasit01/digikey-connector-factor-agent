"""Tests for the workflow rules: parsing, price selection, matching and statistics."""
from connector_agent import units
from connector_agent.matching import compare_parts
from connector_agent.models import Confidence, PriceBreak, Status
from connector_agent.normalize import product_to_part
from connector_agent.pricing import select_price
from connector_agent.stats import exploratory_trend, summarize


# ------------------------------------------------------------------ units
def test_parse_pitch_variants():
    assert units.parse_length_mm('0.100" (2.54mm)') == 2.54
    assert units.parse_length_mm("3.00mm") == 3.0
    assert units.parse_length_mm('0.156"') == 3.962
    assert units.parse_length_mm("-") is None


def test_parse_ranges_and_ratings():
    assert units.parse_temp_range("-40°C ~ 125°C") == (-40.0, 125.0)
    assert units.parse_temp_range("−55°C ~ 105°C (TA)") == (-55.0, 105.0)
    assert units.parse_awg_range("20-24 AWG") == (20, 24)
    assert units.parse_awg_range("22 AWG") == (22, 22)
    assert units.parse_current_a("500mA") == 0.5
    assert units.parse_voltage_v("250VAC/DC") == 250.0
    assert units.parse_ip_codes("IP6K9K, IP67 - Dust Tight, Waterproof") == ["IP6K9K", "IP67"]


# ------------------------------------------------------------------ pricing rules
def pb(*qtys, price=1.0, pkg="Bulk"):
    return [PriceBreak(q, price / (1 + i), pkg, "DK-1") for i, q in enumerate(qtys)]


def test_price_2000_and_4000_uses_2000():
    sel, _ = select_price(pb(1, 100, 2000, 4000), 2500, "USD")
    assert sel.quantity == 2000 and not sel.tie


def test_price_only_10000_uses_10000():
    sel, _ = select_price(pb(10000), 2500, "USD")
    assert sel.quantity == 10000
    assert any("Only one price break" in n for n in sel.notes)


def test_price_tie_uses_lower_and_flags():
    sel, _ = select_price(pb(2000, 3000), 2500, "USD")
    assert sel.quantity == 2000 and sel.tie


def test_price_exact_break():
    sel, _ = select_price(pb(1, 1000, 2500, 5000), 2500, "USD")
    assert sel.quantity == 2500 and not sel.notes


def test_price_unavailable_never_estimated():
    sel, why = select_price([], 2500, "USD")
    assert sel is None and "unavailable" in why.lower()
    sel, _ = select_price([PriceBreak(2500, 0.0, "Bulk", "x")], 2500, "USD")
    assert sel is None


def test_digireel_ignored():
    breaks = [PriceBreak(2500, 0.10, "Digi-Reel®", "a"), PriceBreak(1000, 0.20, "Cut Tape (CT)", "b")]
    sel, _ = select_price(breaks, 2500, "USD")
    assert sel.quantity == 1000 and sel.package == "Cut Tape (CT)"


# ------------------------------------------------------------------ matching
def mk(params: dict, mfr="Molex", mid=900, cat=("Rectangular Connectors", "Rectangular Connectors - Housings")):
    prod = {
        "ManufacturerProductNumber": "P-" + str(abs(hash(str(params))) % 10**6),
        "Manufacturer": {"Id": mid, "Name": mfr},
        "Category": {"Name": cat[0], "ChildCategories": [{"Name": cat[1]}]},
        "ProductStatus": {"Status": "Active"},
        "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()],
        "ProductVariations": [],
    }
    return product_to_part(prod, currency="USD", retrieved_at="t", data_origin="test")


BASE = {
    "Connector Type": "Receptacle", "Contact Type": "Female Socket", "Style": "Board to Cable/Wire",
    "Number of Positions": "4", "Number of Rows": "1", "Pitch": '0.100" (2.54mm)',
    "Mounting Type": "Free Hanging (In-Line)", "Termination": "Crimp", "Fastening Type": "Locking Ramp",
    "Current Rating (Amps)": "3A", "Voltage Rating": "250V", "Operating Temperature": "-40°C ~ 105°C",
    "Wire Gauge": "22-26 AWG", "Housing Material": "Nylon",
}


def test_identical_parts_high_confidence():
    m = compare_parts(mk(BASE), mk(BASE), "unsealed")
    assert not m.rejected and m.confidence == Confidence.HIGH


def test_must_match_conflict_rejects():
    other = dict(BASE, Pitch="2.50mm")
    m = compare_parts(mk(BASE), mk(other), "unsealed")
    assert m.rejected and any("Pitch" in r for r in m.rejection_reasons)


def test_gender_conflict_rejects():
    m = compare_parts(mk(BASE), mk(dict(BASE, **{"Contact Type": "Male Pin"})), "unsealed")
    assert m.rejected


def test_missing_value_is_unknown_not_match():
    other = {k: v for k, v in BASE.items() if k != "Operating Temperature"}
    m = compare_parts(mk(BASE), mk(other), "unsealed")
    f = next(f for f in m.fields if f.key == "temperature")
    assert f.status == Status.UNKNOWN
    full = compare_parts(mk(BASE), mk(BASE), "unsealed")
    assert m.score_pct < full.score_pct


def test_missing_must_field_lowers_confidence():
    other = {k: v for k, v in BASE.items() if k != "Termination"}
    m = compare_parts(mk(BASE), mk(other), "unsealed")
    assert not m.rejected and m.confidence != Confidence.HIGH


def test_lower_current_is_partial_and_material_difference_disclosed():
    other = dict(BASE, **{"Current Rating (Amps)": "2.5A", "Housing Material": "PBT"})
    m = compare_parts(mk(BASE), mk(other), "unsealed")
    st = {f.key: f.status for f in m.fields}
    assert st["current"] == Status.PARTIAL and st["housing_material"] == Status.CONFLICT
    assert not m.rejected
    assert {f.key for f in m.issues()} >= {"current", "housing_material"}


def test_right_angle_vs_vertical_rejects():
    a = dict(BASE, **{"Mounting Type": "Through Hole, Right Angle"})
    b = dict(BASE, **{"Mounting Type": "Through Hole"})
    assert compare_parts(mk(a), mk(b), "wire_to_board").rejected


# ------------------------------------------------------------------ statistics
def test_summary_excludes_missing_rather_than_zero():
    s = summarize([1.1, 1.3])
    assert s.n == 2 and abs(s.mean - 1.2) < 1e-9 and abs(s.median - 1.2) < 1e-9


def test_trend_requires_enough_points():
    t, note = exploratory_trend([(2, 1.1), (3, 1.2), (4, 1.3)])
    assert t is None and "Not enough" in note
    t, note = exploratory_trend([(2, 1.1), (3, 1.2), (4, 1.3), (5, 1.4)])
    assert t is not None and abs(t.slope - 0.1) < 1e-9 and "Exploratory" in note


def test_constant_factor_trend():
    t, note = exploratory_trend([(2, 1.2), (3, 1.2), (4, 1.2), (5, 1.2)])
    assert t.r_squared is None and "constant" in note
