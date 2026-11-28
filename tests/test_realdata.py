"""Regression tests for behaviour found in live Digi-Key data (Nov 2026 calibration run)."""
import pytest

from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.categories import APP_B2B, APP_W2B, APP_W2W, CATEGORIES, application_set
from connector_agent.digikey import DigiKeyClient
from connector_agent.matching import compare_parts, thickness_cmp
from connector_agent.models import Confidence, Status
from connector_agent.normalize import _style_apps, is_connector_body, product_to_part
from connector_agent.sources import LiveSource, SnapshotSource, match_manufacturers

HOUSINGS = ["Connectors, Interconnects", "Rectangular Connectors", "Rectangular Connector Housings"]
HEADERS = ["Connectors, Interconnects", "Rectangular Connectors", "Headers, Male Pins"]
FPC = ["Connectors, Interconnects", "FFC, FPC (Flat Flexible) Connectors",
       "FFC, FPC (Flat Flexible) Connector Assemblies"]


def cat(path):
    node = {"Name": path[-1], "ChildCategories": []}
    for name in reversed(path[:-1]):
        node = {"Name": name, "ChildCategories": [node]}
    return node


def part(params, path=HOUSINGS, mpn="X", mid=23, mfr="Molex", variations=None, **extra):
    prod = {"ManufacturerProductNumber": mpn, "Manufacturer": {"Id": mid, "Name": mfr},
            "Category": cat(path), "ProductStatus": {"Status": "Active"},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()],
            "ProductVariations": variations or [], **extra}
    return product_to_part(prod, currency="USD", retrieved_at="t", data_origin="live")


@pytest.mark.parametrize("style,apps", [
    ("Board to Cable/Wire", {APP_W2B}),
    ("Cable/Wire to Cable/Wire", {APP_W2W}),
    ("Board to Board or Cable", {APP_B2B, APP_W2B}),
    ("Cable/Wire to Cable/Wire or Board", {APP_W2W, APP_W2B}),
    ("Board to Board", {APP_B2B}),
])
def test_digikey_style_values(style, apps):
    assert _style_apps(style) == apps


@pytest.mark.parametrize("raw,gender", [
    ("Non-Gendered", "Non-Gendered (housing)"), ("Male or Female", "Male or Female"),
    ("Forked", "Female"), ("Female Blade Socket", "Female"), ("Blade Pin", "Male"), ("Male Pin", "Male"),
])
def test_contact_gender_values(raw, gender):
    assert part({"Contact Type": raw}).value("contact_gender") == gender


def test_either_gender_does_not_match_female():
    base = {"Connector Type": "Plug", "Contact Type": "Female Socket", "Number of Positions": "2",
            "Mounting Type": "Free Hanging (In-Line)", "Contact Termination": "Crimp"}
    assert compare_parts(part(base), part(dict(base, **{"Contact Type": "Male or Female"})), "wire_to_wire").rejected


def test_fpc_top_and_bottom_is_dual():
    assert part({"Connector/Contact Type": "Contacts, Top and Bottom"}, FPC).value("contact_side").startswith("Dual")


def test_positions_loaded_all():
    assert part({"Number of Positions": "4", "Number of Positions Loaded": "All"}).value("positions_loaded") == 4


def test_ip_rating_in_features_means_sealed():
    p = part({"Features": "Blocked Gasket, IP68, IP6K9K", "Ingress Protection": "-"})
    assert p.value("sealed") is True and p.value("ip_rating") in ("IP68", "IP6K9K")


def test_cable_thickness_range():
    p = part({"FFC, FCB Thickness": "0.13mm ~ 0.38mm"}, FPC)
    assert p.value("cable_thickness") == (0.13, 0.38)
    assert thickness_cmp(0.30, (0.13, 0.38))[0] == Status.MATCH
    assert thickness_cmp((0.13, 0.38), 0.30)[0] == Status.CONFLICT


@pytest.mark.parametrize("path,params,ok", [
    (HOUSINGS, {}, True), (HEADERS, {}, True), (FPC, {}, True),
    (HOUSINGS, {"Accessory Type": "Terminal Position Assurance (TPA)"}, False),
    (["Connectors, Interconnects", "D-Sub, D-Shaped Connectors", "D-Sub Connector Assemblies"], {}, False),
    (["Cable Assemblies", "Flat Flex Jumpers, Cables (FFC, FPC)"], {}, False),
    (["Connectors, Interconnects", "Circular Connectors", "Circular Connector Housings"], {}, False),
])
def test_connector_body_scope(path, params, ok):
    low = {k.lower(): (k, v) for k, v in params.items()}
    assert is_connector_body(path, low)[0] is ok


def test_marketplace_prices_excluded():
    variations = [
        {"DigiKeyProductNumber": "A", "PackageType": {"Name": "Bulk"}, "MarketPlace": True,
         "StandardPricing": [{"BreakQuantity": 2500, "UnitPrice": 0.01}]},
        {"DigiKeyProductNumber": "B", "PackageType": {"Name": "Bulk"}, "MarketPlace": False,
         "StandardPricing": [{"BreakQuantity": 2500, "UnitPrice": 0.20}]},
    ]
    p = part({}, variations=variations)
    assert [b.digikey_pn for b in p.price_breaks] == ["B"]


def test_brand_prefix_preferred_over_mentions():
    mfrs = [{"Id": 1, "Name": "AirBorn, a Molex company"}, {"Id": 2, "Name": "Molex"},
            {"Id": 3, "Name": "Molex - Temp Flex"}]
    assert [m["Id"] for m in match_manufacturers("Molex", mfrs)] == [2, 3]
    assert [m["Id"] for m in match_manufacturers("AirBorn", mfrs)] == [1]


def test_free_hanging_housing_inferred_w2w_and_w2b():
    p = part({"Mounting Type": "Free Hanging (In-Line)", "Connector Type": "Plug"})
    s = p.spec("application")
    assert s.inferred and application_set(s.value) == {APP_W2W, APP_W2B}
    assert CATEGORIES["wire_to_wire"].membership(p)[0] is True


def test_sealed_vs_unsealed_capped_low():
    base = {"Connector Type": "Plug", "Contact Type": "Male Pin", "Number of Positions": "3",
            "Number of Rows": "1", "Pitch": "4.20mm", "Mounting Type": "Free Hanging (In-Line)",
            "Contact Termination": "Crimp", "Style": "Cable/Wire to Cable/Wire"}
    m = compare_parts(part(dict(base, Features="Sealed")), part(base), "wire_to_wire")
    assert not m.rejected and m.confidence == Confidence.LOW


# ------------------------------------------------------------------ live -> snapshot replay
class _R:
    def __init__(self, body):
        self.status_code, self._b, self.headers, self.text = 200, body, {}, ""

    def json(self):
        return self._b


def _prod(mpn, mid, price, pins=2):
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Id": mid, "Name": "TE Connectivity AMP Connectors"
                                                               if mid == 17 else "Molex"},
            "Category": cat(HEADERS), "ProductStatus": {"Status": "Active"},
            "ProductUrl": f"https://www.digikey.com/p/{mpn}",
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in {
                "Connector Type": "Header", "Contact Type": "Male Pin", "Style": "Board to Cable/Wire",
                "Number of Positions": str(pins), "Number of Rows": "1", "Pitch - Mating": '0.100" (2.54mm)',
                "Mounting Type": "Through Hole", "Termination": "Solder"}.items()],
            "ProductVariations": [{"DigiKeyProductNumber": mpn + "-ND", "PackageType": {"Name": "Bulk"},
                                   "StandardPricing": [{"BreakQuantity": 2500, "UnitPrice": price}]}]}


def test_snapshot_replays_live_run_exactly(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    mfrs = {"Manufacturers": [{"Id": 17, "Name": "TE Connectivity AMP Connectors"}, {"Id": 23, "Name": "Molex"}]}

    class Sess:
        def post(self, *a, **k):
            return _R({"access_token": "t", "expires_in": 600})

        def request(self, method, url, json=None, **k):
            if url.endswith("/manufacturers"):
                return _R(mfrs)
            ids = [f["Id"] for f in json["FilterOptionsRequest"].get("ManufacturerFilter", [])]
            prods = [_prod("TE-1", 17, 0.10), _prod("TE-9", 17, 0.50, pins=9)] if "17" in ids else \
                [_prod("MX-1", 23, 0.12), _prod("MX-2", 23, 0.20)]
            return _R({"Products": prods, "ProductsCount": len(prods), "SearchLocaleUsed": {"Currency": "USD"}})

    c = DigiKeyClient("id", "sec"); c.session = Sess()
    live_src = LiveSource(c)
    cfg = dict(categories=["wire_to_board"], comparisons=["Molex"], pins=[2])
    live = ConnectorFactorAgent(live_src).run(RunConfig(**cfg))
    path = tmp_path / "snap.json.gz"
    assert live_src.export_snapshot(path, pins=[2]) == 3  # the 9-position part is dropped
    snap = ConnectorFactorAgent(SnapshotSource(path)).run(RunConfig(**cfg))
    key = lambda r: [(p.baseline.mpn, p.comparison and p.comparison.mpn, p.factor) for p in r.pairs]  # noqa: E731
    assert key(live) == key(snap) and live.pairs[0].factor == pytest.approx(1.2)


def test_far_break_flagged():
    from connector_agent.agent import FAR_BREAK_RATIO
    assert FAR_BREAK_RATIO == 2.0
