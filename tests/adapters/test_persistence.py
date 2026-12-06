"""Frozen runs: only sample_<YYYY-MM-DD> ids, never overwritten in the store; the sample file is read-only input."""

import pytest

from supplier_risk import config
from supplier_risk.adapters.persistence.files.run_files import read_run
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.application.ports import FrozenRunError, RunExistsError, is_frozen
from supplier_risk.application.runs import import_run, record_run, run_meta
from tests.support.fakes import REF


@pytest.mark.parametrize(
    "run_id, frozen",
    [
        ("sample_2026-11-30", True),
        ("sample_2099-01-01", True),
        ("sample_2026-11-30_reval_20261205T195656Z", False),  # derived from a sample: an ordinary run
        ("sample_2026-11-30_resume_20261205T195656Z", False),
        ("sample_latest", False),
        ("sample_2026-11-3", False),
        ("sample_2026-11-30.json", False),
        ("my_sample_2026-11-30", False),
        ("sample_２０２６-11-30", False),  # non-ASCII digits don't count
    ],
)
def test_only_exact_sample_dates_are_frozen(run_id, frozen):
    assert is_frozen(run_id) is frozen


def uow() -> SqlUnitOfWork:
    return SqlUnitOfWork(config.DATABASE_URL)


def test_the_seeded_sample_cannot_be_overwritten_even_when_asked(seeded_db):
    sample = read_run(config.SAMPLE_RUN_PATH)
    tampered = sample.model_copy(update={"warnings": ["tampered"]})
    for overwrite in (False, True):
        with pytest.raises(FrozenRunError), uow() as u:
            u.repo.add_run(tampered, run_meta(tampered, "cli", "x", None), overwrite=overwrite)
    with uow() as u:
        assert u.repo.get_run(sample.run_id).model_dump_json(indent=2) == config.SAMPLE_RUN_PATH.read_text()


def test_a_run_derived_from_the_sample_is_not_frozen(seeded_db):
    derived = read_run(config.SAMPLE_RUN_PATH).model_copy(update={"run_id": "sample_2026-11-30_reval_20261205T195656Z"})
    record_run(uow(), derived, trigger="cli", reference=REF)
    with pytest.raises(RunExistsError) as info:
        record_run(uow(), derived, trigger="cli", reference=REF)  # still not overwritten unless asked...
    assert not isinstance(info.value, FrozenRunError)
    record_run(
        uow(), derived.model_copy(update={"warnings": ["changed"]}), trigger="cli", reference=REF, overwrite=True
    )
    with uow() as u:
        assert u.repo.get_run(derived.run_id).warnings == ["changed"]  # ...but it can be


def test_seeding_reads_the_sample_file_and_never_writes_it(db_url):
    before = config.SAMPLE_RUN_PATH.read_bytes()
    for _ in range(2):
        import_run(uow(), read_run(config.SAMPLE_RUN_PATH))
    assert config.SAMPLE_RUN_PATH.read_bytes() == before
