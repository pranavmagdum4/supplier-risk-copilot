"""The Repository and UnitOfWork contract, on every adapter: in memory, SQLite and PostgreSQL."""

import inspect
from datetime import UTC, datetime

import pytest

from supplier_risk import config
from supplier_risk.adapters.persistence.memory.repository import InMemoryRepository, InMemoryStore, InMemoryUnitOfWork
from supplier_risk.adapters.persistence.sql.repository import SqlRepository, SqlUnitOfWork
from supplier_risk.application.ports import (
    FrozenRunError,
    Repository,
    RunExistsError,
    RunIntegrityError,
    UnitOfWork,
)
from supplier_risk.application.runs import import_run, record_run, run_meta
from supplier_risk.domain.models import Run
from supplier_risk.domain.snapshot import Validation, evidence_id, imported_rules_version, is_search
from tests.support.db import fresh_database
from tests.support.fakes import REF, load_orders

SAMPLE_ID = config.SAMPLE_RUN_ID


def sample() -> Run:
    return Run.model_validate_json(config.SAMPLE_RUN_PATH.read_text())


@pytest.fixture(params=["memory", "sqlite", "postgres"])
def new_uow(request, tmp_path):
    """A factory of units of work over one fresh, empty store."""
    if request.param == "memory":
        store = InMemoryStore()
        return lambda: InMemoryUnitOfWork(store)
    url = fresh_database(request.param, tmp_path)
    return lambda: SqlUnitOfWork(url)


def read(new_uow, fn):
    with new_uow() as uow:
        return fn(uow.repo)


def fingerprint(new_uow) -> list:
    """Everything observable through the port, for before/after comparisons."""

    def collect(repo: Repository) -> list:
        runs = repo.list_runs()
        scopes = sorted({e.scope for e in sample().evidence if e.scope})
        return [
            runs,
            [repo.get_run(m.run_id).model_dump_json() for m in runs],
            [repo.snapshot(m.run_id) for m in runs],
            [repo.evidence_history(s) for s in scopes],
            repo.orders(),
        ]

    return read(new_uow, collect)


# --- Import and exact read-back -------------------------------------------------------------------


def test_imported_sample_reads_back_byte_for_byte(new_uow):
    assert import_run(new_uow(), sample()) == "imported"
    run = read(new_uow, lambda r: r.get_run(SAMPLE_ID))
    assert run.model_dump_json(indent=2) == config.SAMPLE_RUN_PATH.read_text()
    meta = read(new_uow, lambda r: r.get_meta(SAMPLE_ID))
    assert meta.rules_version == imported_rules_version(SAMPLE_ID) and meta.trigger == "import"
    assert meta.status == "COMPLETED" and len(meta.scope) == 8 and meta.reference_version is None


def test_importing_twice_changes_nothing(new_uow):
    import_run(new_uow(), sample())
    before = fingerprint(new_uow)
    assert import_run(new_uow(), sample()) == "unchanged"
    assert fingerprint(new_uow) == before


def test_a_different_run_under_an_existing_id_is_refused(new_uow):
    import_run(new_uow(), sample())
    with pytest.raises(RunExistsError):
        import_run(new_uow(), sample().model_copy(update={"warnings": ["changed"]}))


def test_snapshot_lists_each_scored_record_with_its_verdict(new_uow):
    import_run(new_uow(), sample())
    items = read(new_uow, lambda r: r.snapshot(SAMPLE_ID))
    run = sample()
    assert [(i.evidence_id, i.supplier_id) for i in items] == [(evidence_id(e), e.supplier_id) for e in run.evidence]
    assert [i.position for i in items] == list(range(len(run.evidence)))
    rejected = {i.evidence_id for i in items if i.validation and i.validation.status == "rejected"}
    assert len(rejected) == 4 and all(i.validation is None for i in items if i.supplier_id and not i.validation)


# --- Writing runs ------------------------------------------------------------------------------------


def test_existing_and_frozen_runs_are_protected(new_uow):
    import_run(new_uow(), sample())
    for overwrite in (False, True):
        with pytest.raises(FrozenRunError), new_uow() as uow:
            uow.repo.add_run(sample(), run_meta(sample(), "cli", "rv", None), overwrite=overwrite)
    other = sample().model_copy(update={"run_id": "other"})
    record_run(new_uow(), other, trigger="cli", reference=REF)
    with pytest.raises(RunExistsError):
        record_run(new_uow(), other, trigger="cli", reference=REF)
    changed = other.model_copy(update={"warnings": ["changed"]})
    record_run(new_uow(), changed, trigger="cli", reference=REF, overwrite=True)
    assert read(new_uow, lambda r: r.get_run("other")).warnings == ["changed"]


def test_overwriting_a_run_leaves_evidence_alone(new_uow):
    other = sample().model_copy(update={"run_id": "other"})
    record_run(new_uow(), other, trigger="cli", reference=REF)
    scopes = sorted({e.scope for e in other.evidence if e.scope})
    history = read(new_uow, lambda r: [r.evidence_history(s) for s in scopes])
    record_run(new_uow(), other.model_copy(update={"evidence": other.evidence[:10]}), trigger="cli", reference=REF,
               overwrite=True)  # fmt: skip
    assert read(new_uow, lambda r: [r.evidence_history(s) for s in scopes]) == history
    assert len(read(new_uow, lambda r: r.get_run("other")).evidence) == 10


def test_a_failed_unit_of_work_stores_nothing(new_uow):
    run = sample()
    with pytest.raises(RunIntegrityError), new_uow() as uow:
        uow.repo.add_evidence(run.evidence)  # stored in this unit of work...
        uow.repo.add_run(run, run_meta(run, "cli", "no-validations-under-this-version", None))  # ...which fails
    assert fingerprint(new_uow) == [[], [], [], [[] for _ in sorted({e.scope for e in run.evidence if e.scope})], []]


def test_a_verdict_that_contradicts_the_stored_validation_is_refused(new_uow):
    run = sample().model_copy(update={"run_id": "r1"})
    record_run(new_uow(), run, trigger="cli", reference=REF)
    flipped = [e.model_copy(update={"status": "ok", "rejection_reason": None}) for e in run.evidence]
    with pytest.raises(RunIntegrityError, match="differs from the stored validation"):
        record_run(
            new_uow(), run.model_copy(update={"run_id": "r2", "evidence": flipped}), trigger="cli", reference=REF
        )
    assert not read(new_uow, lambda r: r.run_exists("r2"))


def test_latest_run_and_listing_order(new_uow):
    base = sample()
    for run_id, created in (("old", datetime(2026, 11, 1, tzinfo=UTC)), ("new", datetime(2026, 12, 1, tzinfo=UTC))):
        record_run(new_uow(), base.model_copy(update={"run_id": run_id, "created_at": created}), trigger="cli",
                   reference=REF)  # fmt: skip
    assert [m.run_id for m in read(new_uow, lambda r: r.list_runs())] == ["new", "old"]
    assert read(new_uow, lambda r: r.latest_run()).run_id == "new"


# --- Evidence and validations ---------------------------------------------------------------------------


def test_validations_are_one_per_evidence_and_rules_version(new_uow):
    import_run(new_uow(), sample())
    e = next(e for e in sample().evidence if is_search(e))
    eid = evidence_id(e)
    new = Validation(evidence_id=eid, rules_version="r2", status="rejected", rule_ids=("X",), reasons=("no",))
    with new_uow() as uow:
        assert uow.repo.add_validations([new, new]) == 1
        assert uow.repo.add_validations([new.model_copy(update={"reasons": ("other",)})]) == 0  # first one kept
        uow.commit()
    assert read(new_uow, lambda r: r.latest_validation(eid, "r2")) == new
    assert read(new_uow, lambda r: r.latest_validation(eid)) == new  # the newest
    assert read(new_uow, lambda r: r.latest_validation(eid, imported_rules_version(SAMPLE_ID))).status == "accepted"
    rejudged = read(new_uow, lambda r: r.get_run(SAMPLE_ID, rules_version="r2"))
    judged = next(x for x in rejudged.evidence if evidence_id(x) == eid)
    assert judged.status == "rejected" and judged.rejection_reason == "no"
    assert read(new_uow, lambda r: r.get_run(SAMPLE_ID)).model_dump_json(indent=2) == (
        config.SAMPLE_RUN_PATH.read_text()
    )  # the run itself still reads under its own rules


def test_evidence_history_is_per_key_and_oldest_first(new_uow):
    import_run(new_uow(), sample())
    history = read(new_uow, lambda r: r.evidence_history("country|Taiwan"))
    assert history and all(h.record.scope == "country|Taiwan" for h in history)
    assert [h.record.retrieved_at for h in history] == sorted(h.record.retrieved_at for h in history)
    assert all(h.validation is not None for h in history)
    master = read(new_uow, lambda r: r.evidence_history("supplier|SUP-001"))
    assert sorted(h.record.signal_id for h in master) == ["L3", "S1", "S2", "S3"]


def test_adding_the_same_evidence_twice_stores_it_once(new_uow):
    run = sample()
    with new_uow() as uow:
        first = uow.repo.add_evidence(run.evidence)
        assert uow.repo.add_evidence(run.evidence) == first
        uow.commit()
    assert len(set(first)) == 28 + 32  # 61 links, one search record shared by two suppliers


# --- Master data -------------------------------------------------------------------------------------------


def test_master_data_round_trips_and_upserts(new_uow):
    orders = load_orders()
    with new_uow() as uow:
        assert uow.repo.upsert_orders(orders) == 8
        uow.commit()
    assert read(new_uow, lambda r: r.orders()) == orders
    changed = orders[0].model_copy(update={"supplier": orders[0].supplier.model_copy(update={"otd_rate_12m": 50.0})})
    with new_uow() as uow:
        uow.repo.upsert_orders([changed])
        uow.commit()
    assert read(new_uow, lambda r: r.orders()) == [changed, *orders[1:]]


# --- Append-only by construction ----------------------------------------------------------------------------

MUTATING = ("update", "delete", "remove", "replace", "set_", "modify", "edit", "purge", "drop")


@pytest.mark.parametrize("cls", [Repository, InMemoryRepository, SqlRepository])
def test_no_repository_method_can_change_or_remove_evidence(cls):
    public = [n for n, _ in inspect.getmembers(cls, inspect.isfunction) if not n.startswith("_")]
    assert not [n for n in public if n.startswith(MUTATING)], public
    assert {n for n in public if "evidence" in n} == {"add_evidence", "evidence_history"}


def test_units_of_work_implement_the_protocol():
    def check(uow: UnitOfWork) -> None:  # mypy checks these assignments structurally
        assert {"commit", "rollback", "__enter__", "__exit__"} <= set(dir(uow))

    check(InMemoryUnitOfWork(InMemoryStore()))
    check(SqlUnitOfWork("sqlite://"))
