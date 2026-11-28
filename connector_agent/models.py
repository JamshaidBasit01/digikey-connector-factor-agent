"""Core data models shared across the agent."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class Tier(str, Enum):
    MUST = "Must-match"
    IMPORTANT = "Important"
    SECONDARY = "Secondary"


TIER_WEIGHT = {Tier.MUST: 3.0, Tier.IMPORTANT: 2.0, Tier.SECONDARY: 1.0}


class Status(str, Enum):
    MATCH = "Match"
    PARTIAL = "Partial"
    CONFLICT = "Conflict"
    UNKNOWN = "Unknown"
    NOT_APPLICABLE = "N/A"


class Confidence(str, Enum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"
    REJECTED = "Rejected"


CONFIDENCE_RANK = {
    Confidence.HIGH: 3,
    Confidence.MEDIUM: 2,
    Confidence.LOW: 1,
    Confidence.REJECTED: 0,
}


@dataclass
class SpecValue:
    """One characteristic of a part, with the evidence it came from."""

    raw: str  # value exactly as listed by the source
    value: Any  # normalized, comparable value
    source: str  # human-readable source, e.g. 'Digi-Key listing: "Pitch"'
    source_url: Optional[str] = None
    inferred: bool = False  # True when derived rather than stated explicitly
    note: str = ""

    def display(self) -> str:
        text = self.raw if self.raw not in (None, "") else str(self.value)
        return f"{text} (inferred)" if self.inferred else text


@dataclass
class PriceBreak:
    quantity: int
    unit_price: float
    package: str
    digikey_pn: str


@dataclass
class Part:
    manufacturer: str
    manufacturer_id: str
    mpn: str
    digikey_pn: str
    description: str
    product_url: Optional[str]
    datasheet_url: Optional[str]
    status: str
    category_path: list[str]
    specs: dict[str, SpecValue]
    raw_parameters: dict[str, str]
    price_breaks: list[PriceBreak]
    currency: str
    retrieved_at: str
    data_origin: str  # "live", "snapshot" or "synthetic"
    quantity_available: Optional[int] = None
    lead_weeks: Optional[float] = None  # manufacturer lead time listed by Digi-Key
    in_scope: bool = True  # connector body in a supported Digi-Key category
    scope_reason: str = ""
    datasheet_status: str = "Datasheet not read"

    def spec(self, key: str) -> Optional[SpecValue]:
        return self.specs.get(key)

    def value(self, key: str) -> Any:
        s = self.specs.get(key)
        return None if s is None else s.value

    @property
    def completeness(self) -> int:
        return sum(1 for s in self.specs.values() if not s.inferred)

    @property
    def label(self) -> str:
        return f"{self.manufacturer} {self.mpn}"


@dataclass
class FieldComparison:
    key: str
    label: str
    tier: Tier
    baseline: Optional[SpecValue]
    comparison: Optional[SpecValue]
    status: Status
    note: str = ""

    @property
    def inferred(self) -> bool:
        return bool(
            (self.baseline and self.baseline.inferred)
            or (self.comparison and self.comparison.inferred)
        )


@dataclass
class MatchResult:
    fields: list[FieldComparison]
    score_pct: float
    confidence: Confidence
    rejected: bool
    rejection_reasons: list[str]
    counts: dict[str, int]
    confidence_reason: str

    def issues(self) -> list[FieldComparison]:
        """Fields that differ, are partial, unknown, or rely on inference."""
        return [
            f
            for f in self.fields
            if f.status in (Status.CONFLICT, Status.PARTIAL, Status.UNKNOWN)
            or (f.status == Status.MATCH and f.inferred)
        ]


@dataclass
class PriceSelection:
    quantity: int
    unit_price: float
    package: str
    digikey_pn: str
    currency: str
    tie: bool
    notes: list[str] = field(default_factory=list)
    all_breaks: list[PriceBreak] = field(default_factory=list)
