"""The relational schema (docs/design.md section 7). Change it only together with a migration.

evidence is append-only: no code path updates or deletes it, and database triggers reject it.
Verdicts live in evidence_validation, one row per (evidence, rules_version). A run's snapshot is
run_evidence: the ordered (evidence, supplier) pairs it scored, read under the run's rules_version.
"""

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class TZDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC datetimes on every backend (SQLite stores them naive, in UTC)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: store timezone-aware UTC datetimes")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: TZDateTime(), date: Date(), dict[str, Any]: JSON(), list[Any]: JSON()}


# --- Master data ----------------------------------------------------------------------------------


class SupplierRow(Base):
    __tablename__ = "supplier"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    item_category: Mapped[str] = mapped_column(String(100))
    hs_code: Mapped[str] = mapped_column(String(20))
    origin_country: Mapped[str] = mapped_column(String(100))
    origin_port: Mapped[str] = mapped_column(String(100))
    otd_rate_12m: Mapped[float | None] = mapped_column(Float)
    alternate_qualified: Mapped[bool | None] = mapped_column(Boolean)
    updated_at: Mapped[datetime]


class PurchaseOrderRow(Base):
    __tablename__ = "purchase_order"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("supplier.id"), index=True)
    destination_site: Mapped[str] = mapped_column(String(100))
    destination_country: Mapped[str] = mapped_column(String(100))
    value_usd: Mapped[float | None] = mapped_column(Float)
    promised_date: Mapped[date | None]
    current_eta: Mapped[date | None]
    required_on_site: Mapped[date | None]
    updated_at: Mapped[datetime]


# --- Evidence ----------------------------------------------------------------------------------------


class EvidenceKeyRow(Base):
    """What evidence is gathered for, at its natural grain: e.g. grain "country", key ["Taiwan"]."""

    __tablename__ = "evidence_key"
    __table_args__ = (UniqueConstraint("grain", "key_hash", name="uq_evidence_key_grain_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    grain: Mapped[str] = mapped_column(String(32))
    key_json: Mapped[str] = mapped_column(Text)
    key_hash: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(Text)  # "country|Taiwan", as runs and agents name it
    created_at: Mapped[datetime]


class EvidenceRow(Base):
    """One immutable evidence record. Append-only."""

    __tablename__ = "evidence"
    __table_args__ = (Index("ix_evidence_key_signal_retrieved", "key_id", "signal_id", "retrieved_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)  # domain.snapshot.evidence_id
    key_id: Mapped[int] = mapped_column(ForeignKey("evidence_key.id"))
    signal_id: Mapped[str] = mapped_column(String(4))
    record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    value_num: Mapped[float | None] = mapped_column(Float)
    value_bool: Mapped[bool | None] = mapped_column(Boolean)
    level: Mapped[str | None] = mapped_column(String(10))
    quote: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    source_title: Mapped[str | None] = mapped_column(Text)
    source_domain: Mapped[str | None] = mapped_column(String(255))
    source_verified: Mapped[bool] = mapped_column(Boolean)
    evidence_date: Mapped[date | None]
    date_basis: Mapped[str | None] = mapped_column(String(16))
    effective_date: Mapped[date | None]
    value_basis: Mapped[str | None] = mapped_column(String(16))
    rationale: Mapped[str | None] = mapped_column(Text)
    scope: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime]
    created_at: Mapped[datetime]


class EvidenceValidationRow(Base):
    """The verdict on one evidence record under one rules_version. Revalidation adds rows."""

    __tablename__ = "evidence_validation"
    __table_args__ = (
        UniqueConstraint("evidence_id", "rules_version", name="uq_evidence_validation_evidence_rules"),
        Index("ix_evidence_validation_rules_version", "rules_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence.id"))
    rules_version: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(10))  # accepted | rejected
    rule_ids: Mapped[list[Any]]
    reasons: Mapped[list[Any]]
    warnings: Mapped[list[Any]]
    source_tier: Mapped[int | None] = mapped_column(Integer)
    level_warning: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]


# --- Runs ----------------------------------------------------------------------------------------------


class AssessmentRunRow(Base):
    __tablename__ = "assessment_run"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(24))
    trigger: Mapped[str] = mapped_column(String(16))  # cli | adk | import | resume
    as_of: Mapped[date]
    rules_version: Mapped[str] = mapped_column(String(160))
    reference_version: Mapped[str | None] = mapped_column(String(32))
    scope: Mapped[list[Any]]  # supplier ids
    derived_from: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime | None] = mapped_column(index=True)
    recorded_at: Mapped[datetime]
    # The rest of the run as it was produced, for exact replay.
    suppliers: Mapped[list[Any]]  # SupplierRef snapshot, in run order
    models: Mapped[dict[str, Any]]
    stats: Mapped[dict[str, Any]]
    errors: Mapped[list[Any]]
    warnings: Mapped[list[Any]]
    failed_scopes: Mapped[list[Any]]
    call_log: Mapped[list[Any]]
    grounding_sources: Mapped[list[Any]]


class RunEvidenceRow(Base):
    """The snapshot: which evidence a run scored, for which supplier, in order."""

    __tablename__ = "run_evidence"
    __table_args__ = (Index("ix_run_evidence_evidence", "evidence_id"),)

    run_id: Mapped[str] = mapped_column(ForeignKey("assessment_run.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence.id"))
    supplier_id: Mapped[str] = mapped_column(String(64))


class SupplierScoreRow(Base):
    __tablename__ = "supplier_score"
    __table_args__ = (UniqueConstraint("run_id", "rank", name="uq_supplier_score_run_rank"),)

    run_id: Mapped[str] = mapped_column(ForeignKey("assessment_run.id", ondelete="CASCADE"), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer)
    overall_score: Mapped[float | None] = mapped_column(Float)
    band: Mapped[str | None] = mapped_column(String(16))
    coverage: Mapped[float] = mapped_column(Float)
    known_signals: Mapped[int] = mapped_column(Integer)
    needs_review: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict[str, Any]]  # the full SupplierScore: areas, signals, drivers


class BriefRow(Base):
    __tablename__ = "brief"

    run_id: Mapped[str] = mapped_column(ForeignKey("assessment_run.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str | None] = mapped_column(String(64))
    draft: Mapped[dict[str, Any] | None]
    markdown: Mapped[str | None] = mapped_column(Text)
