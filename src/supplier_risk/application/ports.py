"""Ports: what the use cases need from the outside world, as Protocols. Adapters implement them."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from supplier_risk.domain.keys import KeyJob
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import BriefDraft, GroundingSource, Run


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


class Repository(Protocol):
    """Saved runs. Existing runs are never overwritten unless asked, and frozen runs never."""

    def exists(self, run_id: str) -> bool: ...

    def location(self, run_id: str) -> str:
        """Where the run is or would be stored, for messages."""
        ...

    def save(self, run: Run, *, overwrite: bool = False) -> str:
        """Store the run; returns its location. Raises FrozenRunError if a frozen run with this id
        exists (whatever `overwrite` says) and RunExistsError if any other run exists and
        `overwrite` is False."""
        ...

    def load(self, run_id: str) -> Run: ...

    def latest(self) -> Run | None: ...

    def get(self, run_id: str) -> Run | None:
        """Like load, but None for a missing or unreadable run."""
        ...

    def readable(self) -> list[tuple[str, Run]]:
        """Every run that can be read, as (run_id, run)."""
        ...
