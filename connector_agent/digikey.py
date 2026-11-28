"""Digi-Key Product Information API v4 client (OAuth2 client-credentials flow).

Docs: https://developer.digikey.com/products/product-information-v4
"""
from __future__ import annotations

import gzip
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


class DigiKeyAuthError(DigiKeyError):
    """Credentials rejected or token endpoint unreachable: the whole run must stop."""


class DigiKeyBudgetError(DigiKeyError):
    """The per-run API call budget is used up (protects the shared daily quota)."""


DEFAULT_CALL_BUDGET = 300
DEFAULT_DAILY_CAP = 800

import threading

_USAGE_LOCK = threading.Lock()  # Streamlit sessions are threads in one process


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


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
        call_budget: Optional[int] = DEFAULT_CALL_BUDGET,
        daily_cap: Optional[int] = None,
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
        self.call_budget = call_budget
        self.daily_cap = daily_cap
        self.rate_limit_remaining: Optional[str] = None
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def __repr__(self) -> str:  # never expose credentials in logs or tracebacks
        return f"DigiKeyClient(site={self.site}, currency={self.currency}, host={self.host})"

    # ------------------------------------------------------------------ daily usage guard
    def _usage_path(self) -> Optional[Path]:
        return (self.cache_dir / "usage.json") if self.cache_dir else None

    def calls_today(self) -> int:
        p = self._usage_path()
        if not p or not p.exists():
            return 0
        try:
            u = json.loads(p.read_text(encoding="utf-8"))
            return int(u.get("calls", 0)) if u.get("date") == _today() else 0
        except (OSError, ValueError, TypeError):
            return 0

    def _reserve_daily_call(self):
        """Count one real API call against the shared daily cap (only when a cap is set)."""
        p = self._usage_path()
        if self.daily_cap is None or p is None:
            return
        with _USAGE_LOCK:
            n = self.calls_today()
            if n >= self.daily_cap:
                raise DigiKeyBudgetError(
                    f"Daily Digi-Key call cap for this demo reached ({self.daily_cap} calls, UTC day). "
                    "Use the demo or snapshot source, or try again tomorrow."
                )
            tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({"date": _today(), "calls": n + 1}), encoding="utf-8")
            os.replace(tmp, p)

    # ------------------------------------------------------------------ auth
    def _get_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        try:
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
        except requests.RequestException as e:
            raise DigiKeyAuthError(f"Could not reach the Digi-Key token endpoint ({type(e).__name__}).") from None
        if r.status_code != 200:
            raise DigiKeyAuthError(
                f"Digi-Key authentication failed (HTTP {r.status_code}). Check the Client ID/Secret and "
                "that the app is a Production app subscribed to Product Information V4."
            )
        try:
            body = r.json()
            self._token = body["access_token"]
            self._token_exp = time.time() + float(body.get("expires_in", 600))
        except (ValueError, KeyError, TypeError):
            raise DigiKeyAuthError("Digi-Key token response was not understood.") from None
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
        return self.cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json.gz")

    def _cache_get(self, p: Optional[Path]):
        if not p or not p.exists():
            return None
        if time.time() - p.stat().st_mtime > self.cache_ttl:
            return None
        try:
            return json.loads(gzip.decompress(p.read_bytes()).decode("utf-8"))
        except (OSError, EOFError, ValueError):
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
            if self.call_budget is not None and self.calls_made >= self.call_budget:
                raise DigiKeyBudgetError(
                    f"API call budget for this run reached ({self.call_budget} calls). Narrow the categories or "
                    "pin counts, or raise MAX_API_CALLS_PER_RUN."
                )
            self._reserve_daily_call()
            try:
                r = self.session.request(method, url, headers=self._headers(), json=body, timeout=self.timeout)
            except requests.RequestException as e:
                self.calls_made += 1
                last_err = f"network error ({type(e).__name__})"
                time.sleep(min(2.0 ** attempt, 30.0))
                continue
            self.calls_made += 1
            self.rate_limit_remaining = r.headers.get("X-RateLimit-Remaining", self.rate_limit_remaining)
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError:
                    last_err = "response was not valid JSON"
                    continue
                ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
                if cp:  # atomic write: concurrent sessions never read a half-written file
                    try:
                        tmp = cp.with_name(cp.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
                        tmp.write_bytes(gzip.compress(json.dumps({"retrieved_at": ts, "response": data}).encode()))
                        os.replace(tmp, cp)
                    except OSError:
                        pass  # a full disk must not fail the run; the response is still used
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
            if r.status_code in (401, 403):
                raise DigiKeyAuthError(
                    f"Digi-Key refused the request (HTTP {r.status_code}). Check that the app is subscribed to "
                    "Product Information V4."
                )
            raise DigiKeyError(f"Digi-Key API error HTTP {r.status_code} on {path}: {r.text[:200]}")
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
        call_budget=budget_from_env(),
    )


def budget_from_env() -> int:
    try:
        return max(1, int(os.environ.get("MAX_API_CALLS_PER_RUN", DEFAULT_CALL_BUDGET)))
    except ValueError:
        return DEFAULT_CALL_BUDGET


def daily_cap_from_env() -> int:
    try:
        return max(1, int(os.environ.get("MAX_API_CALLS_PER_DAY", DEFAULT_DAILY_CAP)))
    except ValueError:
        return DEFAULT_DAILY_CAP
