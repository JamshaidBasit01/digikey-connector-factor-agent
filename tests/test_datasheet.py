"""Datasheet evidence, engineer overrides and the derived mating style."""
from connector_agent.datasheet import DatasheetReader, parse_pages
from connector_agent.matching import compare_parts
from connector_agent.normalize import product_to_part

HOUSING = {"Name": "Connectors, Interconnects", "ChildCategories": [
    {"Name": "Rectangular Connectors", "ChildCategories": [{"Name": "Rectangular Connector Housings"}]}]}


def part(params, mpn="P1", ds="https://example.com/ds.pdf"):
    prod = {"ManufacturerProductNumber": mpn, "Manufacturer": {"Id": 23, "Name": "Molex"}, "Category": HOUSING,
            "ProductStatus": {"Status": "Active"}, "DatasheetUrl": ds,
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()]}
    return product_to_part(prod, currency="USD", retrieved_at="t", data_origin="live")


BASE = {"Connector Type": "Plug", "Contact Type": "Female Socket", "Number of Positions": "2",
        "Number of Rows": "1", "Mounting Type": "Free Hanging (In-Line)", "Contact Termination": "Crimp",
        "Fastening Type": "Latch Lock", "Pitch": '0.100" (2.54mm)'}


def test_parse_pages_finds_values_with_page_numbers():
    r = parse_pages([(1, "Current Rating: 3.0A per contact"),
                     (2, "Operating temperature -40 °C to +105 °C; 22-28 AWG; IP67; UV resistant; Voltage 250 V")])
    f = r["fields"]
    assert f["current"] == {"raw": "3.0 A", "page": 1}
    assert f["wire_gauge"]["page"] == 2 and f["ip_rating"]["raw"] == "IP67" and "uv" in f


def test_drawing_without_ratings_yields_no_values():
    assert parse_pages([(1, "PLATING OPTIONS\nA 3.00µm MIN TIN OVER NICKEL\nCIRCUIT NO. VOIDED")])["fields"] == {}


def test_enrich_fills_unknown_only_and_cites_page(tmp_path):
    reader = DatasheetReader(tmp_path / "c.json", allow_download=False)
    reader.cache["https://example.com/ds.pdf"] = parse_pages([(2, "Current Rating 5 A. Operating temperature -40 °C to +125 °C")])
    p = part(dict(BASE, **{"Operating Temperature": "-40°C ~ 105°C"}))
    notes = reader.enrich(p)
    assert p.value("current") == 5.0 and p.spec("current").source == "Datasheet p.2"
    assert p.value("temperature") == (-40.0, 105.0)  # listing value kept
    assert any("current" in n for n in notes) and p.datasheet_status.startswith("Datasheet read")


def test_no_download_when_disabled(tmp_path):
    p = part(BASE, ds="https://example.com/other.pdf")
    DatasheetReader(tmp_path / "c.json", allow_download=False).enrich(p)
    assert p.datasheet_status == "Datasheet not read for this dataset" and p.value("current") is None


def test_engineer_override(tmp_path):
    csv = tmp_path / "o.csv"
    csv.write_text("manufacturer,mpn,field,value,source\nMolex,P1,current,7.5A,Product spec PS-123 p.4\n",
                   encoding="utf-8")
    p = part(BASE)
    DatasheetReader(None, csv, allow_download=False).enrich(p)
    assert p.value("current") == 7.5 and "PS-123" in p.spec("current").source


def test_mating_style_derived_and_not_scored():
    a, b = part(BASE), part(dict(BASE, **{"Fastening Type": "Friction Lock"}), mpn="P2")
    assert a.value("mating_style") == "plug, free hanging (in-line), latch"
    assert a.spec("mating_style").inferred
    m = compare_parts(a, b, "wire_to_wire")
    f = next(x for x in m.fields if x.key == "mating_style")
    assert f.status.value == "Conflict"
    m_same = compare_parts(a, part(BASE, mpn="P3"), "wire_to_wire")
    assert m.counts["compared"] == m_same.counts["compared"]  # mating style is reported, not counted


def test_friendly_status_hides_technical_wording():
    from connector_agent.datasheet import friendly_status
    assert friendly_status("Datasheet not retrievable (HTTP 403)") == "Manufacturer website blocks automated datasheet access"
    assert friendly_status("Datasheet not retrievable (ReadTimeout)") == "Manufacturer website did not respond in time"
    assert "Error" not in friendly_status("Datasheet not retrievable (ConnectionError)")
    assert friendly_status("Datasheet read (2 page(s), 1 value(s) found)").startswith("Datasheet read")


def test_nice_time_formats_iso_timestamps():
    from connector_agent.report import nice_time
    assert nice_time("2026-11-28T09:10:41+00:00") == "28 Nov 2026, 09:10 UTC"
    assert nice_time("dataset (2026-11-28T10:17:43+00:00, USD)", False) == "dataset (28 Nov 2026, 10:17, USD)"
    assert nice_time(None) == ""
