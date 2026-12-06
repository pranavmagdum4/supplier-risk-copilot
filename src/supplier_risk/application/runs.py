"""Storing runs: record a finished run, or import one from a run file. One unit of work each.

A run is stored with its evidence (new records only: evidence is append-only), the validations its
verdicts came from, its snapshot links, scores and brief, all in one transaction.
"""

from typing import Literal

from supplier_risk.application.ports import RunExistsError, RunIntegrityError, RunMeta, UnitOfWork
from supplier_risk.domain.models import Run
from supplier_risk.domain.policy.engine import rules_version
from supplier_risk.domain.reference import ReferenceData
from supplier_risk.domain.snapshot import (
    Validation,
    evidence_id,
    imported_rules_version,
    is_search,
    run_status,
    validation_from_record,
)


def run_meta(
    run: Run, trigger: str, rules_version_: str, reference_version: str | None, derived_from: str | None = None
) -> RunMeta:
    return RunMeta(
        run_id=run.run_id,
        status=run_status(run),
        trigger=trigger,
        as_of=run.as_of,
        rules_version=rules_version_,
        reference_version=reference_version,
        scope=tuple(s.supplier_id for s in run.suppliers),
        created_at=run.created_at,
        derived_from=derived_from,
    )


def _verdicts(run: Run, rules_version_: str) -> list[Validation]:
    """One validation per distinct search record: the verdict the run carries for it."""
    seen: dict[str, Validation] = {}
    for e in run.evidence:
        if is_search(e):
            seen.setdefault(evidence_id(e), validation_from_record(e, rules_version_))
    return list(seen.values())


def _store(uow: UnitOfWork, run: Run, meta: RunMeta, overwrite: bool) -> None:
    uow.repo.add_evidence(run.evidence)
    uow.repo.add_validations(_verdicts(run, meta.rules_version))
    uow.repo.add_run(run, meta, overwrite=overwrite)


def record_run(
    uow: UnitOfWork,
    run: Run,
    *,
    trigger: str,
    reference: ReferenceData,
    derived_from: str | None = None,
    overwrite: bool = False,
) -> RunMeta:
    """Store a run produced under today's rules: its verdicts are recorded under the current rules_version."""
    meta = run_meta(run, trigger, rules_version(reference), reference.version, derived_from)
    with uow:
        _store(uow, run, meta, overwrite)
        uow.commit()
    return meta


ImportOutcome = Literal["imported", "unchanged"]


def import_run(uow: UnitOfWork, run: Run) -> ImportOutcome:
    """Import a run file. Idempotent: importing the same run again changes nothing. A run file doesn't
    say which rules produced its verdicts, so they are stored under imported:<run_id>.

    Refuses (RunExistsError) a different run under an existing id, and (RunIntegrityError) any run
    that would not read back exactly as given."""
    with uow:
        if uow.repo.run_exists(run.run_id):
            stored = uow.repo.get_run(run.run_id)
            if stored is not None and stored.model_dump_json() == run.model_dump_json():
                return "unchanged"
            raise RunExistsError(f"a different run {run.run_id} is already stored")
        meta = run_meta(run, "import", imported_rules_version(run.run_id), None)
        _store(uow, run, meta, overwrite=False)
        stored = uow.repo.get_run(run.run_id)
        if stored is None or stored.model_dump_json() != run.model_dump_json():
            raise RunIntegrityError(f"run {run.run_id} would not read back exactly as imported; nothing stored")
        uow.commit()
    return "imported"
