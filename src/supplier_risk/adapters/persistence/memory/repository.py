"""An in-memory Repository and UnitOfWork with the SQL adapter's semantics, for tests.

A unit of work copies the store's state on entry and publishes it on commit, so an uncommitted or
failed unit of work leaves the store untouched.
"""

import copy
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Self

from supplier_risk.application.ports import (
    FrozenRunError,
    Repository,
    RunExistsError,
    RunIntegrityError,
    RunMeta,
    SnapshotItem,
    StoredEvidence,
    UnitOfWork,
    is_frozen,
)
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import BriefDraft, Evidence, Run, SupplierScore
from supplier_risk.domain.snapshot import (
    Validation,
    apply_validation,
    evidence_id,
    evidence_key,
    key_scope,
    stored_form,
    verdict_problem,
)


@dataclass
class _StoredRun:
    run: Run  # run fields other than evidence, scores, brief are taken from here
    meta: RunMeta
    links: list[tuple[str, str]]  # (evidence_id, supplier_id), in order
    scores: list[SupplierScore]
    brief: tuple[BriefDraft | None, str | None]


@dataclass
class _State:
    orders: dict[str, SupplierOrder] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)  # by evidence id, insertion order
    validations: list[Validation] = field(default_factory=list)  # insertion order = creation order
    runs: dict[str, _StoredRun] = field(default_factory=dict)


class InMemoryStore:
    """Holds the committed state; hand it to InMemoryUnitOfWork."""

    def __init__(self) -> None:
        self.state = _State()


class InMemoryRepository:
    def __init__(self, state: _State) -> None:
        self._s = state

    # --- Master data ---------------------------------------------------------------------------

    def upsert_orders(self, orders: Sequence[SupplierOrder]) -> int:
        changed = [so for so in orders if self._s.orders.get(so.supplier_id) != so]
        for so in changed:
            self._s.orders[so.supplier_id] = so
        return len(changed)

    def orders(self) -> list[SupplierOrder]:
        return [self._s.orders[k] for k in sorted(self._s.orders)]

    # --- Evidence ---------------------------------------------------------------------------------

    def add_evidence(self, records: Sequence[Evidence]) -> list[str]:
        ids = []
        for e in records:
            eid = evidence_id(e)
            self._s.evidence.setdefault(eid, stored_form(e))
            ids.append(eid)
        return ids

    def add_validations(self, validations: Sequence[Validation]) -> int:
        added = 0
        for v in validations:
            if v.evidence_id not in self._s.evidence:
                raise RunIntegrityError(f"validation for unknown evidence {v.evidence_id}")
            if self._find(v.evidence_id, v.rules_version) is None:
                self._s.validations.append(v)
                added += 1
        return added

    def _find(self, eid: str, rules_version: str) -> Validation | None:
        return next((v for v in self._s.validations if v.evidence_id == eid and v.rules_version == rules_version), None)

    def latest_validation(self, evidence_id: str, rules_version: str | None = None) -> Validation | None:
        if rules_version is not None:
            return self._find(evidence_id, rules_version)
        return next((v for v in reversed(self._s.validations) if v.evidence_id == evidence_id), None)

    def evidence_history(self, scope: str) -> list[StoredEvidence]:
        found = [
            StoredEvidence(eid, e, self.latest_validation(eid))
            for eid, e in self._s.evidence.items()
            if key_scope(*evidence_key(e)) == scope
        ]
        return sorted(found, key=lambda s: s.record.retrieved_at)

    # --- Runs ----------------------------------------------------------------------------------------

    def run_exists(self, run_id: str) -> bool:
        return run_id in self._s.runs

    def add_run(self, run: Run, meta: RunMeta, *, overwrite: bool = False) -> None:
        if run.run_id in self._s.runs:
            if is_frozen(run.run_id):
                raise FrozenRunError(f"refusing to overwrite frozen run {run.run_id}")
            if not overwrite:
                raise RunExistsError(f"refusing to overwrite existing run {run.run_id}")
        links = []
        for e in run.evidence:
            eid = evidence_id(e)
            if eid not in self._s.evidence:
                raise RunIntegrityError(f"{e.signal_id} for {e.scope or e.supplier_id}: evidence not stored")
            problem = verdict_problem(e, self._find(eid, meta.rules_version))
            if problem:
                raise RunIntegrityError(problem)
            links.append((eid, e.supplier_id))
        self._s.runs[run.run_id] = _StoredRun(
            run.model_copy(update={"evidence": [], "scores": [], "brief_draft": None, "brief_markdown": None}),
            meta,
            links,
            list(run.scores),
            (run.brief_draft, run.brief_markdown),
        )

    def get_run(self, run_id: str, rules_version: str | None = None) -> Run | None:
        stored = self._s.runs.get(run_id)
        if stored is None:
            return None
        rv = rules_version or stored.meta.rules_version
        evidence = [
            apply_validation(self._s.evidence[eid].model_copy(update={"supplier_id": sid}), self._find(eid, rv))
            for eid, sid in stored.links
        ]
        draft, markdown = stored.brief
        return stored.run.model_copy(
            update={"evidence": evidence, "scores": stored.scores, "brief_draft": draft, "brief_markdown": markdown}
        )

    def get_meta(self, run_id: str) -> RunMeta | None:
        stored = self._s.runs.get(run_id)
        return stored.meta if stored else None

    def list_runs(self) -> list[RunMeta]:
        metas = [r.meta for r in self._s.runs.values()]
        return sorted(metas, key=lambda m: (m.created_at.isoformat() if m.created_at else "", m.run_id), reverse=True)

    def latest_run(self) -> Run | None:
        metas = self.list_runs()
        return self.get_run(metas[0].run_id) if metas else None

    def snapshot(self, run_id: str) -> list[SnapshotItem]:
        stored = self._s.runs.get(run_id)
        if stored is None:
            return []
        rv = stored.meta.rules_version
        return [SnapshotItem(i, eid, sid, self._find(eid, rv)) for i, (eid, sid) in enumerate(stored.links)]


class InMemoryUnitOfWork:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    def __enter__(self) -> Self:
        self._state = copy.deepcopy(self._store.state)
        self.repo = InMemoryRepository(self._state)
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any) -> None:
        self.rollback()

    def commit(self) -> None:
        self._store.state = copy.deepcopy(self._state)

    def rollback(self) -> None:
        self._state = copy.deepcopy(self._store.state)
        self.repo = InMemoryRepository(self._state)


def _conforms(repo: InMemoryRepository, uow: InMemoryUnitOfWork) -> tuple[Repository, UnitOfWork]:
    """Never called: mypy checks here that the classes satisfy the ports."""
    return repo, uow
