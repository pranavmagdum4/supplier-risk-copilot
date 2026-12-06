"""revalidate: today's policy over saved evidence, no model calls."""

from datetime import UTC, datetime

from supplier_risk.application.briefing import rerender
from supplier_risk.application.revalidate import revalidate
from tests.support.fakes import G1_RECORD, L1_RECORD, REF, assess, factories, load_orders, orders

T1_OK = {
    "signal_id": "T1",
    "value": 5.0,
    "value_basis": "exact",
    "evidence_date": "2026-11-20",
    "date_basis": "published",
    "quote": "Current customs duty on HS 851762 is 5% for imports into India.",
}
L1_SEVERE = {
    "signal_id": "L1",
    "level": "medium",
    "evidence_date": "2026-11-25",
    "date_basis": "event",
    "quote": "Keelung port remains severely congested with yard density near 95%.",
}


def _sample_run(run_id="rv", geo=None, logi=None):
    return assess(
        orders("SUP-002"), run_id, factories(geo_records=geo or [G1_RECORD, T1_OK], logi_records=logi or [L1_RECORD])
    )


def _legacy(run, signal_id, **changes):
    """Simulate a record saved before a rule existed."""
    return run.model_copy(
        update={"evidence": [e.model_copy(update=changes) if e.signal_id == signal_id else e for e in run.evidence]}
    )


def _sig(run, sid):
    return next(x for a in run.scores[0].areas for x in a.signals if x.signal_id == sid)


def _revalidate(run):
    return revalidate(run, load_orders(), REF)


def test_revalidate_valid_run_changes_nothing(runs_dir):
    run = _sample_run()
    again, report = _revalidate(run)
    assert report.rejected == [] and report.new_warnings == [] and report.restored == []
    assert [s.model_dump() for s in again.scores] == [s.model_dump() for s in run.scores]
    assert all(e.status == "ok" for e in again.evidence)


def test_revalidate_rejects_event_dated_t1_and_scores_it_as_missing(runs_dir):
    run = _sample_run()
    assert _sig(run, "T1").status == "known"
    legacy = _legacy(run, "T1", date_basis="event")  # allowed before P2.6
    fixed, report = _revalidate(legacy)
    assert [(e.signal_id, "standing rule" in r) for e, r in report.rejected] == [("T1", True)]
    t1 = [e for e in fixed.evidence if e.signal_id == "T1"]
    assert all(e.status == "rejected" and "standing rule" in e.rejection_reason for e in t1)
    sig = _sig(fixed, "T1")
    assert sig.status == "missing" and sig.reason.startswith("rejected: ")
    assert any(w.startswith("rejected T1 for tariff|851762|Taiwan|India") for w in fixed.warnings)
    brief = rerender(fixed).brief_markdown
    assert "T1 rejected" in brief  # data gaps say why the signal is gone


def test_revalidate_attaches_new_warning_without_rejecting(runs_dir):
    run = _sample_run(logi=[L1_SEVERE])
    assert next(e for e in run.evidence if e.signal_id == "L1").level_warning  # checked at record time now
    legacy = _legacy(run, "L1", level_warning=None)  # recorded before the check existed
    fixed, report = _revalidate(legacy)
    assert report.rejected == []
    assert [(e.signal_id, "severely congested" in w) for e, w in report.new_warnings] == [("L1", True)]
    assert _sig(fixed, "L1").status == "known"  # a warning never removes evidence


def test_revalidate_restores_a_record_that_now_passes(runs_dir):
    run = _legacy(_sample_run(), "G1", status="rejected", rejection_reason="old rule")
    assert _sig(_revalidate(run)[0], "G1").status == "known"
    assert [e.signal_id for e in _revalidate(run)[1].restored] == ["G1"]


def test_revalidate_rejects_a_reused_quote(runs_dir):
    run = _sample_run()
    g1 = next(e for e in run.evidence if e.signal_id == "G1")
    copy = g1.model_copy(
        update={
            "signal_id": "G2",
            "record_id": "dup",
            "scope": "country_item|Taiwan|optical transceivers",
            "level": "medium",
            "retrieved_at": datetime(2030, 1, 1, tzinfo=UTC),
        }
    )
    fixed, report = _revalidate(run.model_copy(update={"evidence": [*run.evidence, copy]}))
    assert [(e.signal_id, r) for e, r in report.rejected] == [("G2", "quote already used by G1 for country|Taiwan")]
    assert _sig(fixed, "G1").status == "known"


def test_revalidate_rejects_unverified_source(runs_dir):
    legacy = _legacy(_sample_run(), "G1", source="https://example.org/typed-by-model")
    _, report = _revalidate(legacy)
    assert [e.signal_id for e, _ in report.rejected] == ["G1"]
    assert "copied from one search result line" in report.rejected[0][1]
