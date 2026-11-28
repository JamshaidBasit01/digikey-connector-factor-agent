"""Regression tests for the security / robustness audit findings."""
import io
import json
from pathlib import Path

import openpyxl
import pytest
import requests

from connector_agent import report
from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.digikey import DigiKeyAuthError, DigiKeyBudgetError, DigiKeyClient, DigiKeyError
from connector_agent.normalize import _https
from connector_agent.sources import LiveSource, SnapshotSource

DEMO = Path(__file__).resolve().parents[1] / "data" / "demo" / "synthetic_catalog.json"


def _patched_source(tmp_path, mutate):
    payload = json.loads(DEMO.read_text(encoding="utf-8"))
    mutate(payload)
    p = tmp_path / "cat.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return SnapshotSource(p)


def _inject(payload):
    for r in payload["products"]:
        prod = r["product"]
        if prod["ManufacturerProductNumber"] == "SYN-MX-KK2R":
            prod["ManufacturerProductNumber"] = "=1+1"
            prod["ProductUrl"] = "javascript:alert(1)"
            prod["DatasheetUrl"] = "data:text/html,<script>alert(1)</script>"
            prod["Parameters"].append({"ParameterText": "Contact Shape", "ValueText": '=HYPERLINK("http://x","y")'})
        if prod["ManufacturerProductNumber"] == "SYN-TE-MTE2R":
            prod["Parameters"].append({"ParameterText": "Contact Shape", "ValueText": "Round"})


def test_excel_has_no_formula_cells(tmp_path):
    src = _patched_source(tmp_path, _inject)
    res = ConnectorFactorAgent(src).run(RunConfig(categories=["unsealed"], comparisons=["Molex"], pins=[2]))
    wb = openpyxl.load_workbook(io.BytesIO(report.to_excel(res)))
    formulas = [c.coordinate for ws in wb for row in ws.iter_rows() for c in row if c.data_type == "f"]
    assert formulas == []
    assert "Price breaks" in wb.sheetnames


def test_unsafe_urls_dropped(tmp_path):
    src = _patched_source(tmp_path, _inject)
    res = ConnectorFactorAgent(src).run(RunConfig(categories=["unsealed"], comparisons=["Molex"], pins=[2]))
    p = res.pairs[0]
    assert p.comparison.product_url is None and p.comparison.datasheet_url is None


@pytest.mark.parametrize("url,ok", [
    ("https://www.digikey.com/en/products/detail/x/y/1", True),
    ("//mm.digikey.com/Volume0/ds.pdf", True),
    ("javascript:alert(1)", False), ("data:text/html,x", False), ("file:///etc/passwd", False),
    ("https://x.com/a b", False), (None, False),
])
def test_https_sanitizer(url, ok):
    assert (_https(url) is not None) == ok


def test_markdown_tables_escape_pipes(tmp_path):
    def mut(payload):
        for r in payload["products"]:
            if r["product"]["ManufacturerProductNumber"] == "SYN-MX-KK2R":
                r["product"]["ManufacturerProductNumber"] = "A|B"
    res = ConnectorFactorAgent(_patched_source(tmp_path, mut)).run(
        RunConfig(categories=["unsealed"], comparisons=["Molex"], pins=[2]))
    assert "A\\|B" in report.to_markdown(res)


def test_baseline_never_compared_with_itself_and_duplicates_removed():
    res = ConnectorFactorAgent(SnapshotSource(DEMO)).run(
        RunConfig(categories=["unsealed"], comparisons=["TE Connectivity", "Molex", "molex", " ", "TE"], pins=[2]))
    names = [p.manufacturer for p in res.pairs]
    assert names == ["Molex", "TE"]
    te = res.pairs[1]
    assert te.factor is None and "Same Digi-Key manufacturer as the baseline" in te.reason


# ------------------------------------------------------------------ API client robustness
class R:
    def __init__(self, code, body=None, headers=None, text=""):
        self.status_code, self._b, self.headers, self.text = code, body or {}, headers or {}, text

    def json(self):
        return self._b


class S:
    def __init__(self, post, req):
        self.post_fn, self.req_fn, self.n = post, req, 0

    def post(self, *a, **k):
        return self.post_fn()

    def request(self, *a, **k):
        self.n += 1
        return self.req_fn()


TOKEN = lambda: R(200, {"access_token": "t", "expires_in": 600})  # noqa: E731
MFRS = {"Manufacturers": [{"Id": 17, "Name": "TE Connectivity AMP Connectors"}, {"Id": 900, "Name": "Molex"}]}


def _boom():
    raise requests.ConnectionError("down")


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)


def test_network_failure_on_token_is_auth_error():
    c = DigiKeyClient("id", "sec")
    c.session = S(_boom, lambda: R(200))
    with pytest.raises(DigiKeyAuthError):
        c.manufacturers()


def test_secret_not_in_repr_or_errors():
    c = DigiKeyClient("my-id", "SUPER-SECRET")
    c.session = S(lambda: R(401, text="SUPER-SECRET echoed"), lambda: R(200))
    assert "SUPER-SECRET" not in repr(c)
    with pytest.raises(DigiKeyAuthError) as e:
        c.manufacturers()
    assert "SUPER-SECRET" not in str(e.value)


def test_per_run_budget_caps_calls_and_keeps_partial_results():
    def many():
        return R(200, {**MFRS, "Products": [], "ProductsCount": 0})
    c = DigiKeyClient("id", "sec", call_budget=10)
    c.session = S(TOKEN, many)
    res = ConnectorFactorAgent(LiveSource(c)).run(RunConfig(pins=list(range(1, 41))))
    assert c.session.n <= 10
    assert any("budget" in p.reason for p in res.pairs)
    assert len(res.summaries) == 6 * 3


def test_daily_cap_shared_across_clients(tmp_path):
    def ok():
        return R(200, {**MFRS, "Products": [], "ProductsCount": 0})
    for _ in range(2):
        c = DigiKeyClient("id", "sec", cache_dir=tmp_path, cache_ttl_hours=0, daily_cap=3, call_budget=None)
        c.session = S(TOKEN, ok)
        try:
            for i in range(3):
                c.keyword_search(f"q{i}{_}", [])
        except DigiKeyBudgetError:
            pass
    assert c.calls_today() == 3


def test_search_failure_marks_cell_and_continues():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            return R(200, MFRS)
        return R(500, text="err")
    c = DigiKeyClient("id", "sec")
    c.session = S(TOKEN, flaky)
    res = ConnectorFactorAgent(LiveSource(c)).run(RunConfig(categories=["unsealed"], pins=[2, 3]))
    assert all("Data retrieval failed" in p.reason for p in res.pairs)
    assert len(res.pairs) == 2 * 3


def test_currency_taken_from_response():
    body = {**MFRS, "SearchLocaleUsed": {"Currency": "EUR"}, "ProductsCount": 1, "Products": [{
        "ManufacturerProductNumber": "X1", "Manufacturer": {"Id": 900, "Name": "Molex"},
        "ProductVariations": [{"DigiKeyProductNumber": "X1-ND", "PackageType": {"Name": "Bulk"},
                               "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 1.0}]}]}]}
    c = DigiKeyClient("id", "sec")
    c.session = S(TOKEN, lambda: R(200, body))
    parts = LiveSource(c).search(__import__("connector_agent.categories", fromlist=["x"]).CATEGORIES["unsealed"],
                                 2, ["900"], 50, lambda lv, m: None)
    assert parts[0].currency == "EUR"


def test_auth_error_aborts_run():
    c = DigiKeyClient("id", "sec")
    c.session = S(lambda: R(401), lambda: R(200))
    with pytest.raises(DigiKeyError):
        ConnectorFactorAgent(LiveSource(c)).run(RunConfig(categories=["unsealed"], pins=[2]))
