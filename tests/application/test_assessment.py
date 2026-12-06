"""run_assessment end to end through the real ADK Runner, with scripted fake models."""

import json

from supplier_risk.adapters.agents.adk.collector import AgentFactories
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.reporting_agent import build_reporting_agent
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.application.assessments import fan_out
from supplier_risk.application.ports import KeyResult
from supplier_risk.application.runs import record_run
from supplier_risk.domain.brief import ranking_table
from supplier_risk.domain.keys import KeyJob
from supplier_risk.domain.policy.engine import rules_version
from tests.support.fakes import (
    G1_RECORD,
    L1_RECORD,
    REDIRECT,
    REF,
    SRC,
    ScriptedLlm,
    Tracker,
    assess,
    call,
    evidence_script,
    factories,
    last_response,
    load_orders,
    orders,
    report_script,
    search_script,
    shared_key_orders,
    text,
)


def test_workflow_end_to_end_with_fake_models(db_url):
    tracker = Tracker()
    run = assess(shared_key_orders(), "t1", factories(tracker))
    assert run.errors == []
    # Twin suppliers share every key: one run per grain (5) serves both.
    assert tracker.calls.count("search") == 5
    g1 = [e for e in run.evidence if e.signal_id == "G1"]
    assert sorted(e.supplier_id for e in g1) == ["SUP-001", "SUP-101"]
    e = g1[0]
    assert e.source == REDIRECT and e.source_title == "reuters.com" and e.source_domain == "reuters.com"
    assert e.source_verified is True and e.scope == "country|Taiwan"
    assert str(e.evidence_date) == "2026-11-20" and e.level == "high"
    assert [s.source_id for s in run.grounding_sources] == [SRC]

    s = next(x for x in run.scores if x.supplier_id == "SUP-001")
    g1_score = next(sig for a in s.areas for sig in a.signals if sig.signal_id == "G1")
    assert g1_score.status == "known" and g1_score.score == 70  # engine maps high → 70
    assert run.brief_draft is not None and run.warnings == []
    assert f"{s.overall_score:.1f} {s.band}" in run.brief_markdown

    meta = record_run(SqlUnitOfWork(db_url), run, trigger="cli", reference=REF)
    assert meta.rules_version == rules_version(REF) and meta.status == "COMPLETED"
    with SqlUnitOfWork(db_url) as uow:
        assert uow.repo.get_run("t1").model_dump_json() == run.model_dump_json()


def test_both_taiwan_suppliers_get_the_identical_g1_record():
    tracker = Tracker()
    run = assess(orders("SUP-001", "SUP-002"), "tw", factories(tracker))
    g1 = {e.supplier_id: e for e in run.evidence if e.signal_id == "G1"}
    assert set(g1) == {"SUP-001", "SUP-002"}
    a, b = (g1[k].model_dump(exclude={"supplier_id"}) for k in ("SUP-001", "SUP-002"))
    assert a == b  # same record: id, quote, source, dates, scope, not just the same level
    assert a["record_id"] and a["scope"] == "country|Taiwan"
    assert tracker.calls.count("geo") >= 1


def test_model_text_url_is_rejected_and_fan_out_verifies_uris():
    records = [
        {
            "signal_id": "G2",
            "level": "medium",
            "evidence_date": "2026-11-10",
            "date_basis": "published",
            "quote": "On November 10, 2026 new licence rules covered transceivers",
            "source": "https://example.org/made-up",
        }
    ]
    run = assess(orders("SUP-002"), "t2", factories(geo_records=records))
    assert not [e for e in run.evidence if e.signal_id == "G2"]  # no grounded line holds the quote

    rec = {
        "record_id": "r1",
        "signal_id": "G2",
        "level": "medium",
        "quote": "q",
        "source": "https://x.example/a",
        "evidence_date": "2026-11-10",
        "retrieved_at": "2026-11-29T00:00:00Z",
    }
    job = KeyJob("geo", "country_item|Taiwan|optical transceivers", ("G2",), "", orders("SUP-002"))
    assert fan_out(KeyResult(job, [rec]), set())[0].source_verified is False
    assert fan_out(KeyResult(job, [rec]), {"https://x.example/a"})[0].source_verified is True


def test_key_runs_are_serialized():
    tracker = Tracker()
    assess(load_orders(), "t3", factories(tracker))
    assert tracker.peak == 1  # search concurrency 1: one key run (and so one model call) at a time
    assert tracker.calls.count("search") == 39


def test_failed_key_leaves_signals_missing():
    f = factories()
    f.geo_tariff = lambda rt: (_ for _ in ()).throw(RuntimeError("quota"))
    run = assess(orders("SUP-002"), "t4", f)
    assert any("quota" in e for e in run.errors)
    s = run.scores[0]
    geo = next(a for a in s.areas if a.area == "Geopolitical")
    assert geo.status == "INSUFFICIENT_DATA" and s.needs_review


def test_reporting_failure_still_renders_engine_brief():
    f = factories()
    f.reporting = lambda rt: build_reporting_agent(rt, ScriptedLlm(script=lambda r: text("not json")))
    run = assess(orders("SUP-002"), "t5", f)
    assert any(e.startswith("reporting_agent") for e in run.errors)
    assert "## Top 3 risks" in run.brief_markdown and "Engine drivers:" in run.brief_markdown
    assert "the reporting agent failed" in run.brief_markdown and "drafted by" not in run.brief_markdown


def test_brief_shows_effective_date_basis_and_rationale():
    records = [
        {
            "signal_id": "T2",
            "level": "high",
            "evidence_date": "2026-11-20",
            "date_basis": "published",
            "effective_date": "2027-01-01",
            "quote": "duty on HS 851762 rises to 15% effective January 1, 2027",
        },
        {
            "signal_id": "T1",
            "value": 5.0,
            "value_basis": "exact",
            "evidence_date": "2026-11-20",
            "date_basis": "published",
            "quote": "Current customs duty on HS 851762 is 5%",
        },
    ]
    run = assess(orders("SUP-002"), "eff", factories(geo_records=records))
    t2 = next(e for e in run.evidence if e.signal_id == "T2")
    assert str(t2.effective_date) == "2027-01-01" and str(t2.evidence_date) == "2026-11-20"
    assert t2.date_basis == "published" and t2.rationale
    assert "published 2026-11-20, effective 2027-01-01" in run.brief_markdown
    assert "_The source describes current conditions for 851762._" in run.brief_markdown
    assert run.stats["agent_runs"] == 6 and run.stats["model_calls"] == 0  # fakes bypass ManagedGemini


def test_quote_reused_across_runs_is_dropped_with_warning():
    shared = {
        "evidence_date": "2026-11-20",
        "date_basis": "published",
        "quote": "Protests in Taipei disrupted the capital, officials said.",
    }
    run = assess(
        orders("SUP-002"),
        "dup",
        factories(
            geo_records=[
                {"signal_id": "G1", "level": "high", **shared},
                {"signal_id": "G2", "level": "medium", **shared},
            ]
        ),
    )
    sigs = sorted({e.signal_id for e in run.evidence if not e.source.startswith("csv:")})
    assert "G1" in sigs and "G2" not in sigs
    assert any(w.startswith("dropped G2 for country_item|Taiwan|optical transceivers") for w in run.warnings)


def test_drivers_show_tier():
    run = assess(orders("SUP-002"), "tier")
    g1 = next(e for e in run.evidence if e.signal_id == "G1")
    assert g1.source_tier == 2  # reuters.com
    assert "✓ grounded, tier 2" in run.brief_markdown


def test_ranking_table_shows_domain_not_redirect_url():
    run = assess(orders("SUP-006"), "url")
    table = ranking_table(run.scores)
    assert "vertexaisearch" not in table
    assert "vertexaisearch" not in run.brief_markdown.split("## Ranking")[1]


def test_call_log_records_calls_per_key_run():
    """Model calls are counted through each key run's own runtime, and roll up to the run."""

    class CountingLlm(ScriptedLlm):
        runtime: object = None

        async def generate_content_async(self, llm_request, stream=False):
            self.runtime.stats.count("calls")
            async for r in super().generate_content_async(llm_request, stream):
                yield r

    def make(rt, script):
        return CountingLlm(script=script, runtime=rt)

    f = AgentFactories(
        geo_tariff=lambda rt: build_geo_tariff_agent(
            rt, make(rt, evidence_script([G1_RECORD])), make(rt, search_script)
        ),
        logistics=lambda rt: build_logistics_agent(rt, make(rt, evidence_script([L1_RECORD])), make(rt, search_script)),
        reporting=lambda rt: build_reporting_agent(rt, make(rt, report_script)),
    )
    run = assess(orders("SUP-002"), "log", f)
    log = {c["scope"]: c for c in run.call_log}
    assert len(log) == 5 and all(c["status"] == "ok" for c in log.values())
    g1 = log["country|Taiwan"]
    assert g1["searches"] == 1 and g1["records"] == 1
    assert g1["model_calls"] == 4  # geo: search call, record call, final answer; plus 1 nested search model call
    assert run.stats["model_calls"] == sum(c["model_calls"] for c in log.values()) + 1  # + the brief


def test_search_agent_is_capped_at_two_calls_per_signal():
    """An agent that keeps searching gets refused after 2 searches per signal."""
    attempts = []

    def greedy(req):
        last = last_response(req)
        if last is not None and last.name == "search_agent" and "search limit reached" in json.dumps(last.response):
            return text("Stopping.")
        attempts.append(1)
        return call("search_agent", request=f"query {len(attempts)}")

    tracker = Tracker()
    f = factories(tracker)
    f.geo_tariff = lambda rt: build_geo_tariff_agent(
        rt, ScriptedLlm(script=greedy), ScriptedLlm(script=search_script, tracker=tracker, label="search")
    )
    run = assess(orders("SUP-002"), "cap", f)
    g1 = next(c for c in run.call_log if c["scope"] == "country|Taiwan")
    assert g1["searches"] == 2  # G1 only: 2 per signal
    t = next(c for c in run.call_log if c["scope"] == "tariff|851762|Taiwan|India")
    assert t["searches"] == 4  # T1 + T2
    # Geo runs hit their caps (G1: 2, G2: 2, T1+T2: 4); the two logistics fakes search once each.
    assert tracker.calls.count("search") == 2 + 2 + 4 + 1 + 1
