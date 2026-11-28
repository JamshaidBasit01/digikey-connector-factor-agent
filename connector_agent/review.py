"""Engineer approval, audit trail and a matcher that learns from the decisions.

Every decision is an audit record: when, who, decision, reason, the pair, its score and the status of every
characteristic at the time. Records are appended to data/reviews.csv and can be downloaded or re-uploaded.

Learning: for each characteristic, compare how often pairs were rejected when it did NOT match with the overall
rejection rate. Characteristics whose mismatch predicts rejection get a higher weight, ones engineers ignore get
a lower weight (bounded 0.5x-2.0x, at least 3 decisions with a mismatch). Learned weights produce a "learned
score" shown next to the standard score; the standard matching rules are never changed by them.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from .matching import INFERRED_MATCH_SCORE, SECONDARY_CONFLICT_SCORE, STATUS_SCORE, UNSCORED
from .models import TIER_WEIGHT, Status, Tier

FIELDS = ["time_utc", "reviewer", "decision", "reason", "pair_id", "category", "pins", "baseline_manufacturer",
          "baseline_mpn", "comparison_manufacturer", "comparison_mpn", "match_pct", "confidence", "field_status"]
MIN_DECISIONS = 3


def pair_id(pr) -> str:
    raw = f"{pr.category}|{pr.pins}|{pr.baseline.mpn if pr.baseline else ''}|{pr.comparison.mpn if pr.comparison else ''}"
    return hashlib.sha1(raw.encode()).hexdigest()[:12].upper()


def make_record(pr, reviewer: str, decision: str, reason: str) -> dict:
    return {
        "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
        "reviewer": reviewer.strip()[:80], "decision": decision, "reason": reason.strip()[:500],
        "pair_id": pair_id(pr), "category": pr.category_label, "pins": pr.pins,
        "baseline_manufacturer": pr.baseline.manufacturer, "baseline_mpn": pr.baseline.mpn,
        "comparison_manufacturer": pr.comparison.manufacturer, "comparison_mpn": pr.comparison.mpn,
        "match_pct": round(pr.match.score_pct, 1), "confidence": pr.match.confidence.value,
        "field_status": json.dumps({f.key: f.status.value for f in pr.match.fields}, sort_keys=True),
    }


class ReviewLog:
    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.records: list[dict] = []
        if path and Path(path).exists():
            self.records = self.parse(Path(path).read_text(encoding="utf-8-sig"))

    @staticmethod
    def parse(text: str) -> list[dict]:
        out = []
        for row in csv.DictReader(io.StringIO(text)):
            if row.get("pair_id") and row.get("decision") in ("Approved", "Rejected"):
                out.append({k: row.get(k, "") for k in FIELDS})
        return out

    def add(self, rec: dict):
        self.records.append(rec)
        if self.path:
            try:
                new = not Path(self.path).exists()
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                with Path(self.path).open("a", encoding="utf-8", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=FIELDS)
                    if new:
                        w.writeheader()
                    w.writerow(rec)
            except OSError:
                pass  # read-only hosting: the session log and download remain available

    def merge(self, records: list[dict]):
        seen = {(r["pair_id"], r["time_utc"], r["reviewer"]) for r in self.records}
        for r in records:
            if (r["pair_id"], r["time_utc"], r["reviewer"]) not in seen:
                self.records.append(r)

    def latest(self, pid: str) -> Optional[dict]:
        rows = [r for r in self.records if r["pair_id"] == pid]
        return rows[-1] if rows else None

    def to_csv(self) -> str:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=FIELDS)
        w.writeheader()
        for r in self.records:
            w.writerow({k: (("'" + v) if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in r.items()})
        return buf.getvalue()

    def table(self) -> pd.DataFrame:
        cols = ["time_utc", "reviewer", "decision", "reason", "category", "pins", "baseline_mpn",
                "comparison_manufacturer", "comparison_mpn", "match_pct", "confidence", "pair_id"]
        df = pd.DataFrame(self.records, columns=FIELDS)[cols]
        return df.rename(columns={"time_utc": "Time (UTC)", "reviewer": "Reviewer", "decision": "Decision",
                                  "reason": "Reason", "category": "Category", "pins": "Pins",
                                  "baseline_mpn": "Baseline part", "comparison_manufacturer": "Manufacturer",
                                  "comparison_mpn": "Comparison part", "match_pct": "Match %",
                                  "confidence": "Confidence", "pair_id": "Pair ID"})


def learn(records: list[dict]) -> tuple[dict[str, float], pd.DataFrame]:
    """Weight multiplier per characteristic from approve/reject decisions (latest decision per pair)."""
    latest: dict[str, dict] = {}
    for r in records:
        latest[r["pair_id"]] = r
    recs = list(latest.values())
    if not recs:
        return {}, pd.DataFrame(columns=["Characteristic", "Decisions with mismatch", "Rejected when mismatched",
                                         "Overall rejection rate", "Learned weight"])
    base_rate = sum(r["decision"] == "Rejected" for r in recs) / len(recs)
    stats: dict[str, list[int]] = {}
    for r in recs:
        try:
            fs = json.loads(r["field_status"] or "{}")
        except ValueError:
            continue
        for key, status in fs.items():
            if status in ("Partial", "Conflict", "Unknown"):
                s = stats.setdefault(key, [0, 0])
                s[0] += 1
                s[1] += r["decision"] == "Rejected"
    mult, rows = {}, []
    for key, (n, rej) in sorted(stats.items()):
        rate = rej / n
        m = 1.0 if n < MIN_DECISIONS else max(0.5, min(2.0, 1.0 + 2.0 * (rate - base_rate)))
        mult[key] = round(m, 2)
        rows.append({"Characteristic": key.replace("_", " "), "Decisions with mismatch": n,
                     "Rejected when mismatched": f"{rate * 100:.0f}%", "Overall rejection rate": f"{base_rate * 100:.0f}%",
                     "Learned weight": f"{m:.2f}x" + ("" if n >= MIN_DECISIONS else " (needs 3 decisions)")})
    return mult, pd.DataFrame(rows)


def learned_score(match, mult: dict[str, float]) -> float:
    """Weighted match % recomputed with learned multipliers (same status scores as the standard matcher)."""
    num = den = 0.0
    for f in match.fields:
        if f.key in UNSCORED or f.status == Status.NOT_APPLICABLE:
            continue
        w = TIER_WEIGHT[f.tier] * mult.get(f.key, 1.0)
        if f.status == Status.MATCH and f.inferred:
            sc = INFERRED_MATCH_SCORE
        elif f.status == Status.CONFLICT and f.tier == Tier.SECONDARY:
            sc = SECONDARY_CONFLICT_SCORE
        else:
            sc = STATUS_SCORE.get(f.status, 0.0)
        num += w * sc
        den += w
    return round(100 * num / den, 1) if den else 0.0
