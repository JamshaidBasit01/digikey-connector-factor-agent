"""Digi-Key Product Information API v4 client (OAuth2 client-credentials flow).

Docs: https://developer.digikey.com/products/product-information-v4
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import requests

PROD_HOST = "https://api.digikey.com"
SANDBOX_HOST = "https://sandbox-api.digikey.com"


class DigiKeyError(RuntimeError):
    pass


class DigiKeyClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        site: str = "US",
        language: str = "en",
        currency: str = "USD",
        sandbox: bool = False,
        cache_dir: Optional[Path] = None,
        cache_ttl_hours: float = 24.0,
        timeout: float = 30.0,
    ):
        if not client_id or not client_secret:
            raise DigiKeyError("Digi-Key Client ID and Client Secret are required for live mode.")
        self.client_id = client_id
        self.client_secret = client_secret
        self.site, self.language, self.currency = site, language, currency
        self.host = SANDBOX_HOST if sandbox else PROD_HOST
        self.cache_dir = cache_dir
        self.cache_ttl = cache_ttl_hours * 3600
        self.timeout = timeout
        self._token: Optional[str] = None
        self._token_exp = 0.0
        self.session = requests.Session()
        self.calls_made = 0
        self.cache_hits = 0
        self.rate_limit_remaining: Optional[str] = None
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ auth
    def _get_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        r = self.session.post(
            f"{self.host}/v1/oauth2/token",
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=self.timeout,
        )
        if r.status_code != 200:
            raise DigiKeyError(
                f"Digi-Key authentication failed (HTTP {r.status_code}). Check the Client ID/Secret and "
                f"that the app is a Production app subscribed to Product Information V4. Response: {r.text[:300]}"
            )
        body = r.json()
        self._token = body["access_token"]
        self._token_exp = time.time() + float(body.get("expires_in", 600))
        return self._token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._get_token()}",
            "X-DIGIKEY-Client-Id": self.client_id,
            "X-DIGIKEY-Locale-Site": self.site,
            "X-DIGIKEY-Locale-Language": self.language,
            "X-DIGIKEY-Locale-Currency": self.currency,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    # ------------------------------------------------------------------ cache
    def _cache_path(self, method: str, path: str, body: Any) -> Optional[Path]:
        if not self.cache_dir:
            return None
        key = json.dumps([method, path, body, self.site, self.currency, self.language], sort_keys=True)
        return self.cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")

    def _cache_get(self, p: Optional[Path]):
        if not p or not p.exists():
            return None
        if time.time() - p.stat().st_mtime > self.cache_ttl:
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    # ------------------------------------------------------------------ request
    def request(self, method: str, path: str, body: Any = None) -> tuple[dict, str]:
        """Return (json, retrieved_at_iso). Retries on 429/5xx with backoff."""
        cp = self._cache_path(method, path, body)
        cached = self._cache_get(cp)
        if cached is not None:
            self.cache_hits += 1
            return cached["response"], cached["retrieved_at"]

        url = f"{self.host}/products/v4{path}"
        last_err = ""
        refreshed = False
        for attempt in range(5):
            r = self.session.request(method, url, headers=self._headers(), json=body, timeout=self.timeout)
            self.calls_made += 1
            self.rate_limit_remaining = r.headers.get("X-RateLimit-Remaining", self.rate_limit_remaining)
            if r.status_code == 200:
                data = r.json()
                ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
                if cp:
                    cp.write_text(json.dumps({"retrieved_at": ts, "response": data}), encoding="utf-8")
                return data, ts
            if r.status_code == 401 and not refreshed:
                self._token, refreshed = None, True
                continue
            if r.status_code == 429 or r.status_code >= 500:
                wait = r.headers.get("Retry-After")
                try:
                    delay = min(float(wait), 60.0) if wait else 2.0 ** attempt
                except ValueError:
                    delay = 2.0 ** attempt
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code == 429 and "daily" in r.text.lower():
                    break
                time.sleep(delay)
                continue
            if r.status_code == 404:
                return {}, datetime.now(timezone.utc).isoformat(timespec="seconds")
            raise DigiKeyError(f"Digi-Key API error HTTP {r.status_code} on {path}: {r.text[:300]}")
        raise DigiKeyError(f"Digi-Key API unavailable after retries on {path}: {last_err}")

    # ------------------------------------------------------------------ endpoints
    def manufacturers(self) -> list[dict]:
        data, _ = self.request("GET", "/search/manufacturers")
        return data.get("Manufacturers") or []

    def keyword_search(
        self, keywords: str, manufacturer_ids: list[str], limit: int = 50, offset: int = 0
    ) -> tuple[dict, str]:
        body: dict[str, Any] = {
            "Keywords": keywords,
            "Limit": min(limit, 50),
            "Offset": offset,
            "FilterOptionsRequest": {
                "MarketPlaceFilter": "ExcludeMarketPlace",
            },
            "SortOptions": {"Field": "None", "SortOrder": "Ascending"},
        }
        if manufacturer_ids:
            body["FilterOptionsRequest"]["ManufacturerFilter"] = [{"Id": str(i)} for i in manufacturer_ids]
        return self.request("POST", "/search/keyword", body)

    def product_details(self, product_number: str) -> tuple[dict, str]:
        from urllib.parse import quote

        return self.request("GET", f"/search/{quote(product_number, safe='')}/productdetails")


def client_from_env(cache_dir: Optional[Path] = None) -> DigiKeyClient:
    return DigiKeyClient(
        os.environ.get("DIGIKEY_CLIENT_ID", "").strip(),
        os.environ.get("DIGIKEY_CLIENT_SECRET", "").strip(),
        site=os.environ.get("DIGIKEY_LOCALE_SITE", "US"),
        language=os.environ.get("DIGIKEY_LOCALE_LANGUAGE", "en"),
        currency=os.environ.get("DIGIKEY_LOCALE_CURRENCY", "USD"),
        sandbox=os.environ.get("DIGIKEY_SANDBOX", "false").lower() == "true",
        cache_dir=cache_dir,
    )
