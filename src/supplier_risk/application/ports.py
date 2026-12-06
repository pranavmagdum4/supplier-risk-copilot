"""Ports: what the use cases need from the outside world, as Protocols. Adapters implement them."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol, Self

from supplier_risk.domain.keys import KeyJob
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import BriefDraft, Evidence, GroundingSource, Run
from supplier_risk.domain.snapshot import Validation


@dataclass
class KeyResult:
    """What one evidence-agent run produced for one key."""

    job: KeyJob
    records: list[dict[str, Any]] = field(default_factory=list)  # accepted by the policy engine
    sources: list[GroundingSource] = field(default_factory=list)
    error: str | None = None
    log: dict[str, Any] = field(default_factory=dict)  # calls made by this key run


@dataclass
class BriefResult:
    draft: BriefDraft | None
    model_version: str | None
    error: str | None


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time, timezone-aware UTC."""
        ...

    def today(self) -> date: ...

    def monotonic(self) -> float:
        """Seconds from an arbitrary origin, for durations."""
        ...


class SupplierSource(Protocol):
    def orders(self) -> list[SupplierOrder]:
        """Suppliers with their open purchase order, ordered by supplier id."""
        ...


class EvidenceCollector(Protocol):
    """Collects evidence for one key at a time. One instance per run: it owns the run's model budget."""

    models: dict[str, str]  # configured model names, recorded on the run

    async def collect(self, job: KeyJob, as_of: date) -> KeyResult:
        """Never raises: a failed key comes back with `error` set and its signals missing."""
        ...

    def usage(self) -> dict[str, int]:
        """Model calls made through this collector so far: retries, fallbacks, model_calls."""
        ...


class BriefWriter(Protocol):
    async def write_brief(self, summary_json: str) -> BriefResult:
        """Narrative only; never raises (an error comes back in BriefResult.error)."""
        ...


# Frozen reference runs (runs/sample_<YYYY-MM-DD>.json): never overwritten, by anything. Only the exact
# form counts, so runs derived from a sample (sample_2026-11-30_reval_<ts>) are ordinary runs.
FROZEN_RUN_ID = re.compile(r"sample_[0-9]{4}-[0-9]{2}-[0-9]{2}")


def is_frozen(run_id: str) -> bool:
    return FROZEN_RUN_ID.fullmatch(run_id) is not None


class RunExistsError(Exception):
    """Saving would overwrite an existing run and overwrite was not requested."""


class FrozenRunError(RunExistsError):
    """Saving would overwrite a frozen sample_<YYYY-MM-DD> run. Refused unconditionally."""


class RunIntegrityError(Exception):
    """A run's snapshot disagrees with what is stored (missing evidence, or a verdict that differs
    from the stored validation). The unit of work is rolled back."""


@dataclass(frozen=True)
class RunMeta:
    """What the store records about a run besides its content (design.md section 7)."""

    run_id: str
    status: str  # COMPLETED | COMPLETED_NO_BRIEF | PARTIAL
    trigger: str  # cli | adk | import | resume
    as_of: date
    rules_version: str  # the verdicts the run's snapshot is read under
    reference_version: str | None  # None for imported runs (unknown)
    scope: tuple[str, ...]  # supplier ids
    created_at: datetime | None
    derived_from: str | None = None  # the run a resume started from


@dataclass(frozen=True)
class StoredEvidence:
    evidence_id: str
    record: Evidence  # as stored: no verdict applied (and, for search records, no supplier)
    validation: Validation | None  # the latest, or the one under the requested rules_version


@dataclass(frozen=True)
class SnapshotItem:
    position: int
    evidence_id: str
    supplier_id: str
    validation: Validation | None  # under the run's rules_version; None for master-data records


class Repository(Protocol):
    """The persistent store, by intent. Evidence is append-only: there is no way to change or remove
    a record, only to add records and add validations (verdicts) on them."""

    # Master data
    def upsert_orders(self, orders: Sequence[SupplierOrder]) -> int:
        """Insert new or changed suppliers and their purchase orders; returns how many were written
        (unchanged ones are not rewritten)."""
        ...

    def orders(self) -> list[SupplierOrder]:
        """Every supplier with its open purchase order, by supplier id."""
        ...

    # Evidence (append-only)
    def add_evidence(self, records: Sequence[Evidence]) -> list[str]:
        """Store records not stored yet (identity = domain.snapshot.evidence_id); returns their ids."""
        ...

    def add_validations(self, validations: Sequence[Validation]) -> int:
        """Store verdicts; one per (evidence, rules_version), so existing ones are kept. Returns how many
        were added."""
        ...

    def latest_validation(self, evidence_id: str, rules_version: str | None = None) -> Validation | None:
        """The verdict under `rules_version`, or the most recent one when it is None."""
        ...

    def evidence_history(self, scope: str) -> list[StoredEvidence]:
        """Every record gathered for a key (e.g. "country|Taiwan"), oldest first, with its latest verdict."""
        ...

    # Runs
    def run_exists(self, run_id: str) -> bool: ...

    def add_run(self, run: Run, meta: RunMeta, *, overwrite: bool = False) -> None:
        """Store the run: its row, snapshot links, scores and brief. Its evidence and their validations
        under meta.rules_version must be stored already (RunIntegrityError otherwise). Raises
        FrozenRunError if a frozen run with this id exists (whatever `overwrite` says) and
        RunExistsError if any other run exists and `overwrite` is False."""
        ...

    def get_run(self, run_id: str, rules_version: str | None = None) -> Run | None:
        """The run as stored: its snapshot read under its own rules_version, or under `rules_version`
        (scores and brief stay as stored)."""
        ...

    def get_meta(self, run_id: str) -> RunMeta | None: ...

    def list_runs(self) -> list[RunMeta]:
        """Newest first (created_at, then run id)."""
        ...

    def latest_run(self) -> Run | None: ...

    def snapshot(self, run_id: str) -> list[SnapshotItem]:
        """The evidence a run scored, in order, with the verdicts it was read under."""
        ...


class UnitOfWork(Protocol):
    """One transaction over the repository: `with uow: ...; uow.commit()`. Leaving the block without
    committing rolls everything back, so a run's evidence, validations, links, scores and brief are
    stored together or not at all."""

    @property
    def repo(self) -> Repository:
        """The repository bound to this unit of work's transaction (valid inside the `with` block)."""
        ...

    def __enter__(self) -> Self: ...

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
