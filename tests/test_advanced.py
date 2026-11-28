"""Advanced features: BOM, connection cost, volume curve, risk, price model, negotiation, history, review, PDF."""
import json
from pathlib import Path

import pytest

from connector_agent import bom, certificate, history, negotiation, price_model, review, risk, volume
from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.connection import KitProvider, compare_connection, needs_terminals, series_family
from connector_agent.models import Confidence, PriceBreak
from connector_agent.sources import SnapshotSource

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / "data" / "demo" / "live_snapshot.json.gz"


@pytest.fixture(scope="module")
def res():
    return ConnectorFactorAgent(SnapshotSource(SNAP)).run(RunConfig())


@pytest.fixture(scope="module")
def pair(res):
    return next(p for p in res.pairs if p.included)


# ------------------------------------------------------------------ volume curve
def test_tier_price_uses_applicable_break_and_skips_digi_reel():
    br = [PriceBreak(1, 1.0, "Cut Tape", "a"), PriceBreak(100, 0.8, "Cut Tape", "a"),
          PriceBreak(1000, 0.6, "Cut Tape", "a"), PriceBreak(1000, 0.55, "Tape & Reel", "b"),
          PriceBreak(1, 0.1, "Digi-Reel®", "c")]
    assert volume.tier_price(br, 50)[0] == 1.0
    assert volume.tier_price(br, 999)[0] == 0.8
    assert volume.tier_price(br, 5000)[:2] == (0.55, 1000)
    assert volume.tier_price([PriceBreak(500, 1.0, "Bulk", "x")], 100) is None  # below the smallest break


def test_volume_curve_and_crossover(pair):
    df = volume.pair_curve(pair)
    assert list(df["Quantity"]) == volume.STANDARD_QTYS
    assert df["Factor"].notna().any()
    assert volume.crossovers(df, pair.manufacturer, "TE")
    import pandas as pd
    fake = pd.DataFrame({"Quantity": [100, 1000, 10000], "Factor": [1.2, 1.05, 0.9]})
    assert "From 10,000 units Molex becomes cheaper" in volume.crossovers(fake, "Molex", "TE")[0]


# ------------------------------------------------------------------ risk
def test_risk_levels(pair):
    p = pair.comparison
    p_good = type(p)(**{**p.__dict__, "status": "Active", "quantity_available": 100000, "lead_weeks": 6})
    assert risk.assess(p_good, 2500, 3).level == "Low"
    p_bad = type(p)(**{**p.__dict__, "status": "Obsolete", "quantity_available": 0, "lead_weeks": 30})
    r = risk.assess(p_bad, 2500, 1)
    assert r.level == "High" and r.score == 100 and any("Single source" in d for d in r.drivers)


def test_risk_table_covers_every_pair_with_baseline(res):
    rows = risk.risk_table(res)
    assert len(rows) == sum(1 for p in res.pairs if p.baseline is not None)


# ------------------------------------------------------------------ price model
def test_price_model_effects_and_fair_band(res):
    pm = price_model.fit(res)
    assert pm.n_parts >= price_model.MIN_PARTS and 0 < pm.r2 < 1
    sealed = next(e for e in pm.effects if e.feature == "Sealed")
    assert sealed.reliable and sealed.effect_pct > 0
    assert pm.band >= price_model.FAIR_BAND
    assert set(pm.fair["Assessment"]) <= {"Above fair price", "Below fair price", "Within fair range"}


# ------------------------------------------------------------------ negotiation
def test_negotiation_targets_never_above_current(res):
    df = negotiation.pack(res)
    assert not df.empty and (df["Target price (USD)"] <= df["Current price (USD)"] + 1e-9).all()
    col = f"Savings at {res.config.target_qty:,} units (USD)"
    row = df[df["Reduction %"] > 0].iloc[0]
    assert row[col] == pytest.approx((row["Current price (USD)"] - row["Target price (USD)"]) * res.config.target_qty,
                                     abs=0.05)
    assert "Price review" in negotiation.email_text(res, df)


# ------------------------------------------------------------------ history & alerts
def test_history_alerts(res, tmp_path):
    rec = history.record(res)
    assert history.alerts(rec, rec).empty
    newer = json.loads(json.dumps(rec))
    key = next(iter(newer["parts"]))
    newer["parts"][key]["price"] = (newer["parts"][key]["price"] or 1) * 1.10
    newer["parts"][key]["status"] = "Obsolete"
    al = history.alerts(rec, newer)
    assert {"Price change", "Lifecycle change"} <= set(al["Alert"])
    path = history.save(res, tmp_path)
    assert path.exists() and history.load(tmp_path)[0]["date"] == rec["date"]


# ------------------------------------------------------------------ review & learning
def test_learned_score_equals_standard_without_decisions(res):
    for p in res.pairs:
        if p.match:
            assert review.learned_score(p.match, {}) == pytest.approx(p.match.score_pct, abs=0.06)


def test_review_log_and_learning(res, tmp_path):
    pairs = [p for p in res.pairs if p.match][:4]
    log = review.ReviewLog(tmp_path / "r.csv")
    for p in pairs:
        log.add(review.make_record(p, "=cmd()", "Rejected", "material"))
    again = review.ReviewLog(tmp_path / "r.csv")
    assert len(again.records) == 4 and again.latest(review.pair_id(pairs[0]))["decision"] == "Rejected"
    assert "'=cmd()" in log.to_csv()  # formula-injection guard in the export
    mult, table = review.learn(log.records)
    assert not table.empty and all(0.5 <= m <= 2.0 for m in mult.values())


# ------------------------------------------------------------------ certificate
def test_certificate_pdf(res, pair):
    rec = review.make_record(pair, "Reviewer — QA", "Approved", "OK ≥ spec")
    pdf = certificate.build(pair, res, rec)
    assert pdf[:4] == b"%PDF" and len(pdf) > 2000


# ------------------------------------------------------------------ BOM
def test_bom_parse_aliases_and_combines_duplicates():
    data = b"Mfr Part #;Qty;Mfg\nABC-1;100;TE\nabc-1;50;TE\n;5;x\n"
    lines, warnings = bom.parse(data, "b.csv")
    assert len(lines) == 1 and lines[0].qty == 150 and lines[0].manufacturer == "TE"
    assert any("repeated" in w for w in warnings)
    assert bom.parse(b"Foo,Bar\n1,2\n", "b.csv")[0] == []


def test_bom_analysis_on_dataset():
    lines, _ = bom.parse((ROOT / "data" / "demo" / "sample_bom.csv").read_bytes(), "sample_bom.csv")
    rows = bom.analyse(SnapshotSource(SNAP), lines, ["Molex", "Lear"], Confidence.MEDIUM)
    t = bom.totals(rows)
    assert t["lines"] == 15 and t["analysed"] >= 10 and t["savings"] > 0
    assert rows[-1].status == "Part not found on Digi-Key"
    assert any(o["status"] == "Manufacturer not listed on Digi-Key" for r in rows for o in r.options)
    for r in rows:
        if r.best:
            assert r.best["match"].confidence in (Confidence.HIGH, Confidence.MEDIUM)


# ------------------------------------------------------------------ connection cost
def test_series_family_and_terminal_rule(pair):
    assert series_family("MXP120 34900") == "MXP120"
    assert series_family("Mini-Fit Sigma 200471") == "Mini-Fit Sigma"
    assert needs_terminals(pair.baseline) == ("crimp" in str(pair.baseline.value("termination")).lower())


def test_connection_cost_from_cached_kits(res):
    provider = KitProvider(ROOT / "data" / "demo" / "connection_kits.json")  # cache only, no API
    items = [compare_connection(p, provider, res.config.target_qty) for p in res.pairs]
    items = [i for i in items if i]
    complete = [i for i in items if i.connection_factor is not None]
    assert len(complete) >= 15
    for it in complete:
        for side in (it.baseline, it.comparison):
            assert side.total == pytest.approx(sum(c.unit_price * c.qty_per_connector for c in side.components))
            roles = {c.role for c in side.components}
            assert "Housing" in roles and (("Terminal" in roles) or not side.needs_terminals)


def test_negotiation_counts_each_part_once(res):
    df = negotiation.pack(res)
    assert df["Part"].is_unique
