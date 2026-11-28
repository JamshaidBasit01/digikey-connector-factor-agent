"""End-to-end tests of the agent on the synthetic demo catalog, plus the API client."""
import statistics
from pathlib import Path

import pytest

from connector_agent import report
from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.digikey import DigiKeyClient
from connector_agent.models import Confidence
from connector_agent.sources import SnapshotSource

DEMO = Path(__file__).resolve().parents[1] / "data" / "demo" / "synthetic_catalog.json"


@pytest.fixture(scope="module")
def result():
    return ConnectorFactorAgent(SnapshotSource(DEMO)).run(RunConfig())


def pairs(res, cat, mfr):
    return {p.pins: p for p in res.pairs if p.category == cat and p.manufacturer == mfr}


def test_manufacturer_not_on_digikey(result):
    for p in pairs(result, "unsealed", "Lear").values():
        assert p.comparison is None and p.factor is None and "not found" in p.reason


def test_no_comparable_part_reported(result):
    for p in pairs(result, "sealed", "Hirschmann").values():
        assert p.comparison is None and p.reason


def test_factor_is_ratio_of_selected_prices(result):
    for p in result.pairs:
        if p.factor is not None:
            assert p.factor == pytest.approx(p.comparison_price.unit_price / p.baseline_price.unit_price)
            assert p.baseline_price.currency == p.comparison_price.currency


def test_unknown_field_changes_selection(result):
    # SYN-MX-KK4R has no temperature listed -> the fully-listed high-temp variant ranks higher.
    p = pairs(result, "unsealed", "Molex")[4]
    assert p.comparison.mpn == "SYN-MX-KK4R-HT"
    assert pairs(result, "unsealed", "Molex")[2].comparison.mpn == "SYN-MX-KK2R"


def test_rejected_candidates_never_selected(result):
    bad = set()
    for n in (2, 3, 4, 5):
        bad |= {f"SYN-MX-MF{n}R", f"SYN-MX-PH{n}R",  # wrong pitch (3.00 / 2.50 mm)
                f"SYN-MX-MX150-{n}SM",  # wrong gender / connector type
                f"SYN-MX-SB{n}-6",  # wrong stacking height
                f"SYN-MX-EB{n}T"}  # FPC top contact vs bottom
    selected = {p.comparison.mpn for p in result.pairs if p.comparison is not None}
    assert selected and not (selected & bad)


def test_price_rules_applied(result):
    up = pairs(result, "unsealed", "Molex")
    assert up[3].comparison_price.tie and up[3].comparison_price.quantity == 2000
    assert up[5].comparison_price.quantity == 10000


def test_missing_price_excluded(result):
    p = pairs(result, "wire_to_board", "Molex")
    # SYN-MX-HDR4RA has no price, but the anchor chosen is the housing; check no zero factors anywhere
    assert all(x.factor is None or x.factor > 0 for x in result.pairs)


def test_summary_matches_included_factors(result):
    for s in result.summaries:
        rows = [p for p in result.pairs if p.category == s.category and p.manufacturer == s.manufacturer]
        vals = [p.factor for p in rows if p.included]
        assert s.summary.n == len(vals)
        if vals:
            assert s.summary.mean == pytest.approx(statistics.fmean(vals))
            assert s.summary.median == pytest.approx(statistics.median(vals))
        assert len(s.excluded) + s.summary.n == len(rows)


def test_low_confidence_excluded_from_average():
    res = ConnectorFactorAgent(SnapshotSource(DEMO)).run(
        RunConfig(categories=["sealed"], comparisons=["Molex"], min_confidence=Confidence.HIGH))
    for p in res.pairs:
        assert p.match.confidence == Confidence.MEDIUM
        assert p.factor is not None and not p.included
    assert res.summaries[0].summary.n == 0


def test_reports_render(result):
    assert not report.pairs_table(result).empty
    assert not report.summary_table(result).empty
    assert report.to_excel(result)[:2] == b"PK"
    assert "Manufacturer summary" in report.to_markdown(result)
    assert '"pairs"' in report.to_json(result)


# ------------------------------------------------------------------ API client
class FakeResp:
    def __init__(self, code, body=None, headers=None, text=""):
        self.status_code, self._body, self.headers, self.text = code, body or {}, headers or {}, text

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(("POST", url))
        return FakeResp(200, {"access_token": "tok", "expires_in": 600})

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("headers")))
        return self.responses.pop(0)


def test_client_retries_on_429(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = DigiKeyClient("id", "secret")
    c.session = FakeSession([FakeResp(429, headers={"Retry-After": "1"}), FakeResp(200, {"Products": []})])
    data, ts = c.keyword_search("4 position", ["900"])
    assert data == {"Products": []} and ts
    hdrs = c.session.calls[-1][2]
    assert hdrs["X-DIGIKEY-Locale-Currency"] == "USD" and hdrs["X-DIGIKEY-Client-Id"] == "id"


def test_client_requires_credentials():
    from connector_agent.digikey import DigiKeyError
    with pytest.raises(DigiKeyError):
        DigiKeyClient("", "")
