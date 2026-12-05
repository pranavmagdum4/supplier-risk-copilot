"""Typed records shared by agents, engine and API."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from supplier_risk.domain.signals import Area, Band, Level, SignalId

MAX_QUOTE_WORDS = 25


class Evidence(BaseModel):
    """One observation for one signal of one supplier. Agents fill these; they never score."""

    supplier_id: str
    signal_id: SignalId
    value: bool | float | None = None  # numeric signals (S1-S3, T1) and boolean L3
    level: Level | None = None  # categorical signals (G1-G3, T2, L1, L2)
    quote: str | None = None
    source: str  # URL or csv:data/suppliers.csv#<supplier_id>
    evidence_date: date | None = None  # publish date of the source; None => stale. Drives staleness.
    effective_date: date | None = None  # when the change takes or took effect; never drives staleness
    retrieved_at: datetime
    source_title: str | None = None  # from grounding metadata (URIs may be redirect links)
    source_domain: str | None = None
    source_verified: bool = False  # True only if `source` is in the run's grounding chunks
    source_tier: int | None = None  # 1 official, 2 established press, 3 other; None for CSV
    date_basis: Literal["published", "event"] | None = None  # what evidence_date is, as stated in the text
    value_basis: Literal["exact", "range_max"] | None = None  # T1: one rate, or the highest of a range
    rationale: str | None = None  # one sentence linking the quote to this key
    level_warning: str | None = None  # e.g. the quote says "suspended" but the level is medium
    status: Literal["ok", "rejected"] = "ok"  # rejected by a later validator pass; scored like missing
    rejection_reason: str | None = None
    scope: str | None = None  # key the evidence was gathered for, e.g. "country|Taiwan"
    record_id: str | None = None  # same id on every supplier's copy of one key-level record

    @field_validator("quote")
    @classmethod
    def _quote_short(cls, q: str | None) -> str | None:
        if q is not None and len(q.split()) > MAX_QUOTE_WORDS:
            raise ValueError(f"quote must be {MAX_QUOTE_WORDS} words or fewer")
        return q


SignalStatus = Literal["known", "missing", "stale"]


class SignalScore(BaseModel):
    signal_id: SignalId
    area: Area
    status: SignalStatus
    score: int | None = None  # None unless status == "known"
    value: bool | float | None = None
    level: Level | None = None
    quote: str | None = None
    source: str | None = None
    evidence_date: date | None = None
    effective_date: date | None = None
    date_basis: Literal["published", "event"] | None = None
    value_basis: Literal["exact", "range_max"] | None = None
    rationale: str | None = None
    source_tier: int | None = None
    source_domain: str | None = None
    reason: str | None = None  # why missing/stale


class AreaScore(BaseModel):
    area: Area
    status: Literal["OK", "INSUFFICIENT_DATA"]
    score: float | None = None  # mean of known signals; None if INSUFFICIENT_DATA
    known_signals: int
    total_signals: int
    signals: list[SignalScore]


class Driver(BaseModel):
    signal_id: SignalId
    score: int
    area_scored: bool  # False => its area is INSUFFICIENT_DATA, so it doesn't count toward overall
    quote: str | None
    source: str | None
    evidence_date: date | None
    effective_date: date | None = None
    date_basis: Literal["published", "event"] | None = None
    value_basis: Literal["exact", "range_max"] | None = None
    rationale: str | None = None
    source_tier: int | None = None
    source_domain: str | None = None


class SupplierRef(BaseModel):
    supplier_id: str
    supplier_name: str
    item_category: str | None = None
    hs_code: str | None = None
    origin_country: str | None = None
    origin_port: str | None = None
    destination_site: str | None = None
    destination_country: str | None = None


class SupplierScore(BaseModel):
    supplier_id: str
    supplier_name: str
    overall_score: float | None  # None when every area is INSUFFICIENT_DATA
    band: Band | None
    coverage: float = Field(ge=0, le=1)  # known_signals / 11
    known_signals: int
    needs_review: bool
    areas: list[AreaScore]
    drivers: list[Driver]  # top 3 known signals across all areas


class GroundingSource(BaseModel):
    """One Google Search grounding chunk seen during a run."""

    source_id: str  # stable id shown to agents, e.g. "src-1a2b3c"
    uri: str
    title: str | None = None
    domain: str | None = None
    snippets: list[str] = Field(default_factory=list)  # response segments grounded in this chunk


class RiskNarrative(BaseModel):
    """Reporting-agent prose for one top risk. Numbers come from the engine, not from here."""

    supplier_id: str
    why_it_matters: str
    mitigation: str
    owner_role: str


class BriefDraft(BaseModel):
    """Structured reporting-agent output; rendered together with engine values."""

    headline: str
    top_risks: list[RiskNarrative]


class Run(BaseModel):
    run_id: str
    as_of: date
    suppliers: list[SupplierRef]
    evidence: list[Evidence]
    scores: list[SupplierScore]
    created_at: datetime | None = None
    models: dict[str, str] = Field(default_factory=dict)
    grounding_sources: list[GroundingSource] = Field(default_factory=list)
    brief_draft: BriefDraft | None = None
    brief_markdown: str | None = None
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    stats: dict[str, float] = Field(default_factory=dict)  # duration_s, agent_runs, model_calls, retries, fallbacks
    failed_scopes: list[str] = Field(default_factory=list)  # key runs to retry with --resume
    call_log: list[dict[str, Any]] = Field(
        default_factory=list
    )  # per key run: scope, status, model calls, searches, ...
