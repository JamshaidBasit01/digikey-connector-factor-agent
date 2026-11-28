"""Datasheet evidence: fills characteristics the Digi-Key listing leaves Unknown.

Two sources, both recorded with provenance:
  1. Rule-based extraction from the manufacturer's PDF datasheet text (no AI service, no cost).
     Values carry 'Datasheet p.N' as their source. Listing values are never overwritten.
  2. Engineer-verified overrides in data/spec_overrides.csv (manufacturer, mpn, field, value, source).

Results are cached in a JSON file so a dataset run never re-downloads datasheets.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Callable, Optional

import requests

from . import units
from .models import Part, SpecValue

MAX_PDF_BYTES = 15 * 1024 * 1024
TIMEOUT = 8  # seconds; slow or blocked hosts are reported, never retried in a loop

# field -> (label, parser for override text)
FIELD_PARSERS: dict[str, Callable] = {
    "current": units.parse_current_a,
    "voltage": units.parse_voltage_v,
    "temperature": units.parse_temp_range,
    "wire_gauge": units.parse_awg_range,
    "pitch": units.parse_length_mm,
    "uv": lambda t: "UV Resistant" if re.search(r"\buv\b|ultraviolet", str(t), re.I) else None,
    "ip_rating": lambda t: (max(units.parse_ip_codes(t), key=units.ip_rank) if units.parse_ip_codes(t) else None),
    "mating_style": lambda t: units.clean(t) or None,
    "locking": lambda t: units.clean(t) or None,
    "keying": lambda t: "Keyed/Polarized" if str(t).strip() else None,
}

# Datasheet text patterns (first match per field wins; searched page by page).
_PATTERNS: list[tuple[str, re.Pattern, Callable[[re.Match], object], Callable[[re.Match], str]]] = [
    ("current", re.compile(r"current(?:\s+rating)?[^\n\d]{0,40}?(\d+(?:\.\d+)?)\s*(A|amps?)\b", re.I),
     lambda m: float(m.group(1)), lambda m: f"{m.group(1)} A"),
    ("voltage", re.compile(r"voltage(?:\s+rating)?[^\n\d]{0,40}?(\d+(?:\.\d+)?)\s*(V|VAC|VDC|volts?)\b", re.I),
     lambda m: float(m.group(1)), lambda m: f"{m.group(1)} {m.group(2)}"),
    ("temperature", re.compile(r"(-\s?\d{2,3})\s*°?\s*C?\s*(?:to|~|…|\.\.)\s*\+?\s?(\d{2,3})\s*°?\s*C", re.I),
     lambda m: (float(m.group(1).replace(" ", "")), float(m.group(2))),
     lambda m: f"{m.group(1).replace(' ', '')}°C to {m.group(2)}°C"),
    ("wire_gauge", re.compile(r"(\d{2})\s*(?:-|to|~|–)\s*(\d{2})\s*AWG", re.I),
     lambda m: (min(int(m.group(1)), int(m.group(2))), max(int(m.group(1)), int(m.group(2)))),
     lambda m: f"{m.group(1)}-{m.group(2)} AWG"),
    ("ip_rating", re.compile(r"\bIP\s?([0-6])(K?)([0-9])(K?)\b"),
     lambda m: "IP" + "".join(m.groups()).upper(), lambda m: "IP" + "".join(m.groups()).upper()),
    ("uv", re.compile(r"\bUV[\s-]*(?:resistant|stabili[sz]ed|rated|protected)\b|ultraviolet", re.I),
     lambda m: "UV Resistant", lambda m: m.group(0)),
]


def friendly_status(status: str) -> str:
    """Plain-language datasheet status (also rewrites technical wording stored in older caches)."""
    s = status or ""
    m = re.match(r"Datasheet not retrievable \((.*)\)", s)
    if not m:
        return s
    why = m.group(1)
    if why in ("HTTP 401", "HTTP 403"):
        return "Manufacturer website blocks automated datasheet access"
    if why in ("HTTP 404", "HTTP 410"):
        return "Datasheet link is no longer available"
    if "Timeout" in why:
        return "Manufacturer website did not respond in time"
    return "Manufacturer website was unavailable"


class DatasheetReader:
    def __init__(self, cache_path: Optional[Path] = None, overrides_path: Optional[Path] = None,
                 allow_download: bool = True):
        self.cache_path = cache_path
        self.allow_download = allow_download
        self.cache: dict[str, dict] = {}
        if cache_path and cache_path.exists():
            try:
                self.cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.cache = {}
        self.overrides = self._load_overrides(overrides_path)
        self.dirty = False

    # ------------------------------------------------------------------ overrides
    @staticmethod
    def _load_overrides(path: Optional[Path]) -> dict[tuple[str, str], list[dict]]:
        out: dict[tuple[str, str], list[dict]] = {}
        if not path or not path.exists():
            return out
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                mpn = (row.get("mpn") or "").strip()
                fld = (row.get("field") or "").strip()
                if mpn and fld in FIELD_PARSERS and (row.get("value") or "").strip():
                    out.setdefault(((row.get("manufacturer") or "").strip().lower(), mpn), []).append(row)
        return out

    # ------------------------------------------------------------------ extraction
    def extract(self, url: Optional[str]) -> dict:
        """Return {'status': str, 'fields': {key: {'raw', 'page'}}} for a datasheet URL (cached)."""
        if not url:
            return {"status": "No datasheet link listed", "fields": {}}
        if url in self.cache:
            return self.cache[url]
        if not self.allow_download:
            return {"status": "Datasheet not read for this dataset", "fields": {}}
        result = self._download_and_parse(url)
        self.cache[url] = result
        self.dirty = True
        return result

    def _download_and_parse(self, url: str) -> dict:
        try:
            r = requests.get(url, timeout=TIMEOUT, stream=True,
                             headers={"User-Agent": "Mozilla/5.0 (connector-factor-agent)"})
            if r.status_code != 200:
                return {"status": f"Datasheet not retrievable (HTTP {r.status_code})", "fields": {}}
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_PDF_BYTES:
                    return {"status": "Datasheet too large to read", "fields": {}}
        except requests.RequestException as e:
            return {"status": f"Datasheet not retrievable ({type(e).__name__})", "fields": {}}
        if not data.startswith(b"%PDF"):
            return {"status": "Datasheet link is a web page, not a PDF", "fields": {}}
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            pages = [(i + 1, (p.extract_text() or "")) for i, p in enumerate(reader.pages[:20])]
        except Exception:  # malformed or encrypted PDF
            return {"status": "Datasheet PDF could not be read", "fields": {}}
        if not any(t.strip() for _, t in pages):
            return {"status": "Datasheet PDF has no text layer (scanned image)", "fields": {}}
        return parse_pages(pages)

    def save(self):
        if self.cache_path and self.dirty:
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(json.dumps(self.cache, indent=1, sort_keys=True), encoding="utf-8")
                self.dirty = False
            except OSError:
                pass

    # ------------------------------------------------------------------ enrichment
    def enrich(self, part: Part) -> list[str]:
        """Fill Unknown (or inferred) characteristics from overrides, then the datasheet. Returns notes."""
        notes: list[str] = []
        for row in self.overrides.get((part.manufacturer.lower(), part.mpn), []) + \
                self.overrides.get(("", part.mpn), []):
            key = row["field"].strip()
            val = FIELD_PARSERS[key](row["value"])
            if val is None:
                continue
            part.specs[key] = SpecValue(row["value"].strip(), val,
                                        f"Engineer-verified: {(row.get('source') or 'datasheet').strip()}",
                                        part.datasheet_url, note="Spec override file")
            notes.append(f"{key} from engineer-verified override")
        ds = self.extract(part.datasheet_url)
        part.datasheet_status = friendly_status(ds["status"])
        for key, hit in ds["fields"].items():
            current = part.specs.get(key)
            if current is not None and not current.inferred:
                continue  # never overwrite a value the listing states
            pat = next(p for p in _PATTERNS if p[0] == key)
            m = pat[1].search(hit["raw"]) if key not in ("uv",) else None
            if key == "uv":
                val = "UV Resistant"
            elif key == "temperature":
                val = units.parse_temp_range(hit["raw"].replace(" to ", " ~ "))
            elif key == "wire_gauge":
                val = units.parse_awg_range(hit["raw"])
            elif key == "current":
                val = units.parse_current_a(hit["raw"])
            elif key == "voltage":
                val = units.parse_voltage_v(hit["raw"])
            else:
                val = hit["raw"] if m else None
            if val is None:
                continue
            part.specs[key] = SpecValue(hit["raw"], val, f"Datasheet p.{hit['page']}", part.datasheet_url,
                                        note="Extracted from the manufacturer datasheet text")
            if key == "ip_rating" and units.ip_water_level(str(val)) is not None:
                prev = part.specs.get("sealed")
                if prev is None or prev.inferred:
                    part.specs["sealed"] = SpecValue(hit["raw"], units.ip_water_level(str(val)) >= 4,
                                                     f"Datasheet p.{hit['page']}", part.datasheet_url,
                                                     note="Sealing from datasheet IP rating")
            notes.append(f"{key} from datasheet p.{hit['page']}")
        return notes


def parse_pages(pages: list[tuple[int, str]]) -> dict:
    """Apply the datasheet patterns to (page number, text) pairs."""
    fields: dict[str, dict] = {}
    for key, pat, _, fmt in _PATTERNS:
        for page_no, text in pages:
            m = pat.search(text)
            if m:
                fields[key] = {"raw": fmt(m), "page": page_no}
                break
    return {"status": f"Datasheet read ({len(pages)} page(s), {len(fields)} value(s) found)", "fields": fields}
