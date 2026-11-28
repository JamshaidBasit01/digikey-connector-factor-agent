"""Data sources: live Digi-Key API, or a recorded snapshot / synthetic catalog for demos."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Protocol

from .categories import CategoryDef
from .digikey import DigiKeyClient
from .models import Part
from .normalize import product_to_part

Logger = Callable[[str, str], None]  # (level, message)


def match_manufacturers(query: str, manufacturers: list[dict]) -> list[dict]:
    """Digi-Key lists brands as several entries (e.g. 'TE Connectivity AMP Connectors')."""
    q = query.strip()
    if not q:
        return []
    pat = re.compile(rf"(^|\b){re.escape(q)}(\b|$)", re.I)
    hits = [m for m in manufacturers if pat.search(m.get("Name", ""))]
    return sorted(hits, key=lambda m: m.get("Name", ""))


class DataSource(Protocol):
    origin: str  # "live", "snapshot" or "synthetic"
    currency: str
    description: str

    def manufacturers(self) -> list[dict]: ...

    def search(self, category: CategoryDef, pins: int, manufacturer_ids: list[str],
               max_results: int, log: Logger) -> list[Part]: ...


class LiveSource:
    origin = "live"

    def __init__(self, client: DigiKeyClient):
        self.client = client
        self.currency = client.currency
        self.description = f"Live Digi-Key Product Information API v4 (site {client.site}, {client.currency})"
        self._mfrs: Optional[list[dict]] = None
        self.recorded: dict[str, dict] = {}  # key -> {"retrieved_at", "product"} for snapshot export

    def manufacturers(self) -> list[dict]:
        if self._mfrs is None:
            self._mfrs = self.client.manufacturers()
        return self._mfrs

    def search(self, category, pins, manufacturer_ids, max_results, log):
        seen: dict[str, Part] = {}
        for term in category.search_terms:
            kw = term.format(n=pins)
            offset = 0
            while offset < max_results:
                data, ts = self.client.keyword_search(kw, manufacturer_ids, limit=50, offset=offset)
                products = data.get("Products") or []
                total = data.get("ProductsCount") or 0
                # Use the currency Digi-Key actually priced in, not the one requested.
                used = (data.get("SearchLocaleUsed") or {}).get("Currency") or self.currency
                if used != self.currency:
                    log("warn", f"Digi-Key priced this search in {used}, not {self.currency}")
                for prod in products:
                    mpn = prod.get("ManufacturerProductNumber") or ""
                    mid = str((prod.get("Manufacturer") or {}).get("Id") or "")
                    key = f"{mid}|{mpn}"
                    if key in seen:
                        continue
                    self.recorded[key] = {"retrieved_at": ts, "product": prod}
                    seen[key] = product_to_part(prod, currency=used, retrieved_at=ts, data_origin="live")
                log("info", f'Digi-Key search "{kw}": {len(products)} results (offset {offset}, total {total})')
                offset += 50
                if not products or offset >= total:
                    break
        return list(seen.values())

    def export_snapshot(self, path: Path, note: str = "") -> int:
        payload = {
            "meta": {
                "origin": "snapshot",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "currency": self.currency,
                "site": self.client.site,
                "note": note or "Recorded from the live Digi-Key Product Information API v4.",
            },
            "manufacturers": self.manufacturers(),
            "products": list(self.recorded.values()),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        return len(self.recorded)


class SnapshotSource:
    """Replays a recorded product pool. Searching filters the pool by manufacturer;
    pin-count and category filtering happen in the agent exactly as in live mode."""

    def __init__(self, path: Path):
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        meta = payload.get("meta") or {}
        self.meta = meta
        self.origin = meta.get("origin", "snapshot")
        self.currency = meta.get("currency", "USD")
        when = meta.get("created_at", "unknown date")
        self.description = (
            f"{'SYNTHETIC demo catalog' if self.origin == 'synthetic' else 'Recorded Digi-Key snapshot'}"
            f" ({when}, {self.currency})"
        )
        self._mfrs = payload.get("manufacturers") or []
        self._products = payload.get("products") or []

    def manufacturers(self) -> list[dict]:
        return self._mfrs

    def search(self, category, pins, manufacturer_ids, max_results, log):
        ids = {str(i) for i in manufacturer_ids}
        out = []
        for rec in self._products:
            prod = rec["product"]
            if str((prod.get("Manufacturer") or {}).get("Id")) in ids:
                out.append(product_to_part(prod, currency=self.currency,
                                           retrieved_at=rec.get("retrieved_at", ""), data_origin=self.origin))
        log("info", f"Snapshot pool: {len(out)} products for the selected manufacturer IDs")
        return out
