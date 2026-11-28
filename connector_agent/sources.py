"""Data sources: live Digi-Key API, or a recorded snapshot / synthetic catalog for demos."""
from __future__ import annotations

import gzip
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Protocol

from .categories import CategoryDef
from .digikey import DigiKeyAuthError, DigiKeyBudgetError, DigiKeyClient, DigiKeyError
from .models import Part
from .normalize import product_to_part

Logger = Callable[[str, str], None]  # (level, message)


def search_key(category_key: str, pins: int, manufacturer_ids) -> str:
    return f"{category_key}|{pins}|{','.join(sorted(str(i) for i in manufacturer_ids))}"


def match_manufacturers(query: str, manufacturers: list[dict]) -> list[dict]:
    """Digi-Key lists brands as several entries (e.g. 'TE Connectivity AMP Connectors')."""
    q = query.strip()
    if not q:
        return []
    # Prefer entries that start with the brand name ("TE Connectivity AMP Connectors", "Molex - Temp Flex");
    # entries that merely mention it ("AirBorn, a Molex company") are separate brands and are used
    # only when nothing starts with the name.
    starts = re.compile(rf"^{re.escape(q)}(\b|$)", re.I)
    hits = [m for m in manufacturers if starts.search(m.get("Name", "").strip())]
    if not hits:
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
        self.searches: dict[str, list[str]] = {}  # search key -> product keys, for exact replay

    def manufacturers(self) -> list[dict]:
        if self._mfrs is None:
            self._mfrs = self.client.manufacturers()
        return self._mfrs

    def search(self, category, pins, manufacturer_ids, max_results, log):
        seen: dict[str, Part] = {}
        skey = search_key(category.key, pins, manufacturer_ids)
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
                    log("warn", f"Digi-Key priced these listings in {used} instead of {self.currency}")
                for prod in products:
                    mpn = prod.get("ManufacturerProductNumber") or ""
                    mid = str((prod.get("Manufacturer") or {}).get("Id") or "")
                    key = f"{mid}|{mpn}"
                    if key in seen:
                        continue
                    self.recorded[key] = {"retrieved_at": ts, "product": prod}
                    seen[key] = product_to_part(prod, currency=used, retrieved_at=ts, data_origin="live")
                log("info", f'Digi-Key search "{kw}": {offset + len(products)} of {total} listings retrieved')
                self.searches[skey] = list(seen)
                offset += 50
                if not products or offset >= total:
                    break
        return list(seen.values())

    def lookup(self, mpn: str) -> list[Part]:
        """Parts whose manufacturer part number matches ``mpn`` (Digi-Key product details)."""
        mpn = (mpn or "").strip()
        if not mpn:
            return []
        try:
            data, ts = self.client.product_details(mpn)
        except (DigiKeyAuthError, DigiKeyBudgetError):
            raise
        except DigiKeyError:  # unknown part number or temporary error: reported as "not found"
            return []
        prod = data.get("Product") or {}
        if not prod or str(prod.get("ManufacturerProductNumber", "")).strip().lower() != mpn.lower():
            return []
        key = f"{(prod.get('Manufacturer') or {}).get('Id')}|{prod.get('ManufacturerProductNumber')}"
        self.recorded[key] = {"retrieved_at": ts, "product": prod}
        return [product_to_part(prod, currency=self.currency, retrieved_at=ts, data_origin="live")]

    def export_snapshot(self, path: Path, note: str = "", pins: Optional[list[int]] = None) -> int:
        """Write a compact, replayable snapshot (gzip when the path ends in .gz).

        Only connector-body products with a requested position count are kept, and only the
        fields the agent reads, so the file stays small enough to ship with a demo."""
        products, kept = [], set()
        for key, rec in self.recorded.items():
            prod = rec["product"]
            part = product_to_part(prod, currency=self.currency, retrieved_at=rec["retrieved_at"], data_origin="live")
            if not part.in_scope or (pins and part.value("positions") not in pins):
                continue
            kept.add(key)
            products.append({"key": key, "retrieved_at": rec["retrieved_at"], "product": _slim(prod)})
        payload = {
            "meta": {
                "origin": "snapshot",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "currency": self.currency,
                "site": self.client.site,
                "note": note or "Recorded from the live Digi-Key Product Information API v4.",
            },
            "manufacturers": self.manufacturers(),
            "products": products,
            "searches": {k: [x for x in v if x in kept] for k, v in self.searches.items()},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        path.write_bytes(gzip.compress(raw) if str(path).endswith(".gz") else raw)
        return len(products)


def _slim_category(node):
    if not isinstance(node, dict):
        return None
    kids = [_slim_category(k) for k in (node.get("ChildCategories") or [])[:1]]
    return {"Name": node.get("Name"), "ChildCategories": [k for k in kids if k]}


def _slim(prod: dict) -> dict:
    """Keep only what the agent reads (specs, prices, links, status)."""
    keep = ("ManufacturerProductNumber", "Manufacturer", "Description", "ProductUrl", "DatasheetUrl",
            "ProductStatus", "Discontinued", "EndOfLife", "QuantityAvailable", "ManufacturerLeadWeeks")
    out = {k: prod.get(k) for k in keep if k in prod}
    out["Category"] = _slim_category(prod.get("Category"))
    out["Parameters"] = [{"ParameterText": q.get("ParameterText"), "ValueText": q.get("ValueText")}
                         for q in prod.get("Parameters") or []]
    out["ProductVariations"] = [{
        "DigiKeyProductNumber": v.get("DigiKeyProductNumber"),
        "PackageType": {"Name": (v.get("PackageType") or {}).get("Name")},
        "MarketPlace": v.get("MarketPlace"),
        "StandardPricing": v.get("StandardPricing") or [],
    } for v in prod.get("ProductVariations") or []]
    return out


class SnapshotSource:
    """Replays a recorded product pool. Searching filters the pool by manufacturer;
    pin-count and category filtering happen in the agent exactly as in live mode."""

    def __init__(self, path: Path):
        data = Path(path).read_bytes()
        if str(path).endswith(".gz"):
            data = gzip.decompress(data)
        payload = json.loads(data.decode("utf-8"))
        meta = payload.get("meta") or {}
        self.meta = meta
        self.origin = meta.get("origin", "snapshot")
        self.currency = meta.get("currency", "USD")
        when = meta.get("created_at", "unknown date")
        self.description = (
            f"{'Synthetic test catalog' if self.origin == 'synthetic' else 'Digi-Key Product Information API v4 dataset'}"
            f" ({when}, {self.currency})"
        )
        self._mfrs = payload.get("manufacturers") or []
        self._products = payload.get("products") or []
        self._by_key = {r["key"]: r for r in self._products if r.get("key")}
        self._searches = payload.get("searches") or {}

    def manufacturers(self) -> list[dict]:
        return self._mfrs

    def lookup(self, mpn: str) -> list[Part]:
        """Parts in the dataset whose manufacturer part number matches ``mpn`` (case-insensitive)."""
        if not hasattr(self, "_by_mpn"):
            self._by_mpn: dict[str, list[dict]] = {}
            for rec in self._products:
                k = str(rec["product"].get("ManufacturerProductNumber", "")).strip().lower()
                self._by_mpn.setdefault(k, []).append(rec)
        return [product_to_part(r["product"], currency=self.currency, retrieved_at=r.get("retrieved_at", ""),
                                data_origin=self.origin)
                for r in self._by_mpn.get((mpn or "").strip().lower(), [])]

    def search(self, category, pins, manufacturer_ids, max_results, log):
        ids = {str(i) for i in manufacturer_ids}
        skey = search_key(category.key, pins, manufacturer_ids)
        if skey in self._searches:  # exact replay of the recorded live search
            out = [product_to_part(self._by_key[k]["product"], currency=self.currency,
                                   retrieved_at=self._by_key[k].get("retrieved_at", ""), data_origin=self.origin)
                   for k in self._searches[skey] if k in self._by_key]
            log("info", f"Digi-Key search results: {len(out)} connector listings with the requested position counts")
            return out
        out = []
        for rec in self._products:
            prod = rec["product"]
            if str((prod.get("Manufacturer") or {}).get("Id")) in ids:
                out.append(product_to_part(prod, currency=self.currency,
                                           retrieved_at=rec.get("retrieved_at", ""), data_origin=self.origin))
        log("info", f"Digi-Key dataset: {len(out)} listings for the selected manufacturers")
        return out
