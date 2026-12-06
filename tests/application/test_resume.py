"""resume_assessment: retry only failed keys, keep everything else."""

from supplier_risk.adapters.agents.adk.collector import AgentFactories
from tests.support.fakes import G1_RECORD, Tracker, assess, factories, orders, prompt, resume


def failing_geo(good: AgentFactories, fails_when: str):
    """A geo factory whose model raises a fake 429 when the prompt contains `fails_when`."""

    def make(rt):
        agent = good.geo_tariff(rt)
        original = agent.model.script  # ScriptedLlm

        def script(req):
            if fails_when in prompt(req):
                raise RuntimeError("429 RESOURCE_EXHAUSTED (fake)")
            return original(req)

        agent.model.script = script
        return agent

    return make


TAIWAN_G1 = "Origin country: Taiwan. Signals for this run: G1."


def _run_with_failed_taiwan_g1(run_id: str, geo_records=None):
    first = factories(geo_records=geo_records)
    first.geo_tariff = failing_geo(factories(geo_records=geo_records), TAIWAN_G1)
    return assess(orders("SUP-002"), run_id, first)


def _sig(run, sid):
    return next(x for a in run.scores[0].areas for x in a.signals if x.signal_id == sid)


def test_resume_retries_only_failed_keys_and_merges(runs_dir):
    run = _run_with_failed_taiwan_g1("res")
    assert run.failed_scopes == ["country|Taiwan"]
    assert not [e for e in run.evidence if e.signal_id == "G1"]
    assert _sig(run, "G1").status == "missing"
    l1_ids = {e.record_id for e in run.evidence if e.signal_id == "L1"}

    tracker = Tracker()
    resumed = resume(run, factories(tracker))
    assert tracker.calls.count("search") == 1  # only the failed key was searched again
    assert resumed.failed_scopes == [] and not any(e.startswith("country|") for e in resumed.errors)
    g1 = [e for e in resumed.evidence if e.signal_id == "G1"]
    assert len(g1) == 1 and g1[0].scope == "country|Taiwan"
    assert {e.record_id for e in resumed.evidence if e.signal_id == "L1"} == l1_ids  # untouched
    assert _sig(resumed, "G1").status == "known" and _sig(resumed, "G1").score == 70
    assert resumed.stats["resumes"] == 1 and [c["scope"] for c in resumed.call_log][-1] == "country|Taiwan"
    assert "## Top 3 risks" in resumed.brief_markdown


def test_resume_drops_quotes_already_in_the_run(runs_dir):
    taipei = "Protests in Taipei disrupted the capital, officials said."
    g2 = {
        "signal_id": "G2",
        "level": "medium",
        "evidence_date": "2026-11-20",
        "date_basis": "published",
        "quote": taipei,
    }
    run = _run_with_failed_taiwan_g1("res2", geo_records=[g2])
    assert run.failed_scopes == ["country|Taiwan"] and [e.signal_id for e in run.evidence if e.quote == taipei] == [
        "G2"
    ]
    # The retried G1 run comes back with the quote G2 already uses.
    resumed = resume(run, factories(geo_records=[G1_RECORD]))
    assert not [e for e in resumed.evidence if e.signal_id == "G1"]
    assert any(w.startswith("dropped G1 for country|Taiwan: quote already used by G2") for w in resumed.warnings)


def test_resume_legacy_run_uses_scopes_named_in_errors(runs_dir):
    run = assess(orders("SUP-002"), "legacy")
    legacy = run.model_copy(
        update={
            "failed_scopes": [],
            "errors": ["port|Keelung: _ResourceExhaustedError: 429"],
            "evidence": [e for e in run.evidence if e.signal_id != "L1"],
        }
    )
    tracker = Tracker()
    resumed = resume(legacy, factories(tracker))
    assert tracker.calls.count("logistics") >= 1 and tracker.calls.count("geo") == 0
    assert [e.scope for e in resumed.evidence if e.signal_id == "L1"] == ["port|Keelung"]


def test_resume_revalidates_existing_records(runs_dir):
    from tests.application.test_revalidate import _legacy, _sample_run

    run = _legacy(_sample_run(), "T1", date_basis="event")
    resumed = resume(run)
    assert all(e.status == "rejected" for e in resumed.evidence if e.signal_id == "T1")
    assert _sig(resumed, "T1").reason.startswith("rejected: ")
