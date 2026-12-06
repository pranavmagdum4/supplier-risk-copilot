"""Evidence identity, validations and snapshot reconstruction (domain/snapshot.py)."""

from collections import Counter

from supplier_risk import config
from supplier_risk.application.revalidate import revalidate
from supplier_risk.domain.models import Run
from supplier_risk.domain.policy.engine import rules_version
from supplier_risk.domain.snapshot import (
    apply_validation,
    evidence_content,
    evidence_id,
    evidence_key,
    has_default_verdict,
    is_search,
    run_status,
    validation_from_record,
)
from tests.support.fakes import REF, load_orders


def sample() -> Run:
    return Run.model_validate_json(config.SAMPLE_RUN_PATH.read_text())


def test_every_sample_record_round_trips_through_content_and_validation():
    run = sample()
    for e in run.evidence:
        stored = e.model_copy(update={"status": "ok", "rejection_reason": None, "level_warning": None})
        v = validation_from_record(e, "rv") if is_search(e) else None
        assert apply_validation(stored, v) == e
        assert evidence_id(stored) == evidence_id(e)  # the verdict is not part of the identity


def test_search_copies_share_one_id_and_master_data_records_do_not():
    run = sample()
    ids = Counter(evidence_id(e) for e in run.evidence if is_search(e))
    assert len(ids) == 28 and sum(ids.values()) == 29  # one record serves two suppliers
    csv_ids = {evidence_id(e) for e in run.evidence if not is_search(e)}
    assert len(csv_ids) == 32 and all(has_default_verdict(e) for e in run.evidence if not is_search(e))
    assert all("supplier_id" not in evidence_content(e) for e in run.evidence if is_search(e))


def test_evidence_keys():
    run = sample()
    lane = next(e for e in run.evidence if e.scope and e.scope.startswith("lane|"))
    assert evidence_key(lane) == ("lane", (lane.scope.split("|")[1],))
    csv = next(e for e in run.evidence if not is_search(e))
    assert evidence_key(csv) == ("supplier", (csv.supplier_id,))
    assert evidence_key(lane.model_copy(update={"scope": None})) == ("unscoped", ())


def test_rejected_record_validation():
    e = next(e for e in sample().evidence if e.status == "rejected")
    v = validation_from_record(e, "imported:x")
    assert v.status == "rejected" and v.reasons == (e.rejection_reason,) and v.rule_ids == ()


def test_run_status():
    run = sample()
    assert run_status(run) == "COMPLETED"
    assert run_status(run.model_copy(update={"brief_draft": None})) == "COMPLETED_NO_BRIEF"
    assert run_status(run.model_copy(update={"failed_scopes": ["port|Keelung"]})) == "PARTIAL"


def test_revalidation_yields_one_validation_per_search_record_under_the_current_rules():
    run = sample()
    fixed, report = revalidate(run, load_orders(), REF)
    assert report.rules_version == rules_version(REF)
    assert len(report.validations) == 28 and {v.rules_version for v in report.validations} == {report.rules_version}
    by_id = {v.evidence_id: v for v in report.validations}
    for e in fixed.evidence:
        if is_search(e):
            assert apply_validation(e, by_id[evidence_id(e)]) == e
    rejected = [v for v in report.validations if v.status == "rejected"]
    assert len(rejected) == 4 and all(v.rule_ids and v.reasons for v in rejected)
