"""Command-line runner.

Examples:
  python cli.py --demo
  python cli.py --live --categories unsealed sealed --pins 2 3 4 5 --out reports/
  python cli.py --live --record-snapshot data/demo/live_snapshot.json.gz
  python cli.py --live --history data/history
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.categories import CATEGORIES
from connector_agent.datasheet import DatasheetReader
from connector_agent.digikey import client_from_env
from connector_agent.models import Confidence
from connector_agent import report
from connector_agent.sources import LiveSource, SnapshotSource

ROOT = Path(__file__).resolve().parent
DEFAULT_DEMO = ROOT / "data" / "demo" / "synthetic_catalog.json"


def main(argv=None) -> int:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser(description="Digi-Key connector manufacturer price-factor agent")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="use the live Digi-Key API (needs .env keys)")
    mode.add_argument("--demo", action="store_true", help="use the synthetic demo catalog (default)")
    mode.add_argument("--snapshot", type=Path, help="replay a recorded snapshot JSON")
    ap.add_argument("--baseline", default="TE Connectivity")
    ap.add_argument("--compare", nargs="+", default=["Molex", "Hirschmann", "Lear"])
    ap.add_argument("--categories", nargs="+", default=list(CATEGORIES), choices=list(CATEGORIES))
    ap.add_argument("--pins", nargs="+", type=int, default=[2, 3, 4, 5])
    ap.add_argument("--qty", type=int, default=2500)
    ap.add_argument("--min-confidence", default="Medium", choices=["High", "Medium", "Low"])
    ap.add_argument("--max-results", type=int, default=100, help="max results per search term (live)")
    ap.add_argument("--out", type=Path, help="folder for Excel / Markdown / JSON reports")
    ap.add_argument("--record-snapshot", type=Path, help="(live) save every retrieved product to this JSON")
    ap.add_argument("--history", type=Path, help="folder to record this run for price history and alerts")
    a = ap.parse_args(argv)

    if a.live:
        client = client_from_env(cache_dir=ROOT / "data" / "cache")
        source = LiveSource(client)
    else:
        source = SnapshotSource(a.snapshot or DEFAULT_DEMO)

    cfg = RunConfig(baseline=a.baseline, comparisons=a.compare, categories=a.categories, pins=a.pins,
                    target_qty=a.qty, min_confidence=Confidence(a.min_confidence),
                    max_results_per_search=a.max_results)
    reader = DatasheetReader(ROOT / "data" / "demo" / "datasheet_extracts.json", ROOT / "data" / "spec_overrides.csv",
                             allow_download=a.live)
    agent = ConnectorFactorAgent(source, progress=lambda f, m: print(f"[{f:4.0%}] {m}", file=sys.stderr),
                                 datasheets=reader)
    res = agent.run(cfg)
    reader.save()

    print("\n" + report.summary_table(res).to_markdown(index=False))
    print("\n" + report.pairs_table(res)[
        ["Category", "Pins", "Manufacturer", "Comparison part", "Match %", "Confidence",
         "Selected quantity", f"Baseline price ({res.currency})", f"Comparison price ({res.currency})",
         "Factor", "In average", "Flags / exclusion reason"]].to_markdown(index=False))

    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "connector_factors.xlsx").write_bytes(report.to_excel(res))
        (a.out / "connector_factors.md").write_text(report.to_markdown(res), encoding="utf-8")
        (a.out / "connector_factors.json").write_text(report.to_json(res), encoding="utf-8")
        print(f"\nReports written to {a.out}", file=sys.stderr)
    if a.history:
        from connector_agent import history
        path = history.save(res, a.history)
        print(f"History record written to {path}", file=sys.stderr)
    if a.live and a.record_snapshot:
        n = source.export_snapshot(a.record_snapshot, pins=a.pins)
        print(f"Snapshot with {n} products saved to {a.record_snapshot}", file=sys.stderr)
    if a.live:
        print(f"Digi-Key API calls: {client.calls_made}, cache hits: {client.cache_hits}, "
              f"rate limit remaining: {client.rate_limit_remaining}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
