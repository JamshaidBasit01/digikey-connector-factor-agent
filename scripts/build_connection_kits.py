"""Record Digi-Key associated components (terminals, seals, mating halves) and their volume prices for every
matched pair in the dataset, so the full-connection cost works without API calls.

    python scripts/build_connection_kits.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from connector_agent.agent import ConnectorFactorAgent, RunConfig  # noqa: E402
from connector_agent.connection import KitProvider, compare_connection  # noqa: E402
from connector_agent.datasheet import DatasheetReader  # noqa: E402
from connector_agent.digikey import client_from_env  # noqa: E402
from connector_agent.sources import SnapshotSource  # noqa: E402


def main() -> int:
    load_dotenv(ROOT / ".env")
    client = client_from_env(cache_dir=ROOT / "data" / "cache")
    reader = DatasheetReader(ROOT / "data" / "demo" / "datasheet_extracts.json", ROOT / "data" / "spec_overrides.csv",
                             allow_download=False)
    res = ConnectorFactorAgent(SnapshotSource(ROOT / "data" / "demo" / "live_snapshot.json.gz"),
                               datasheets=reader).run(RunConfig())
    provider = KitProvider(ROOT / "data" / "demo" / "connection_kits.json", client)
    done = 0
    for pr in res.pairs:
        it = compare_connection(pr, provider, res.config.target_qty)
        if it:
            done += 1
            print(f"{pr.category_label} {pr.pins}p {pr.manufacturer}: factor {it.connection_factor}", flush=True)
            provider.save()
    provider.save()
    print(f"{done} pairs; API calls {client.calls_made}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
