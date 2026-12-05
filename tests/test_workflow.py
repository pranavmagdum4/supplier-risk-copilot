"""Workflow tests with scripted fake models. No test here reaches Gemini."""

import asyncio
import json
import re
from collections.abc import AsyncGenerator, Callable
from datetime import date

import pytest
from google.adk.models import BaseLlm, Gemini, LlmRequest, LlmResponse
from google.genai import errors, types

from supplier_risk.domain.models import BriefDraft, RiskNarrative, SupplierRef
from supplier_risk import config
from supplier_risk.adapters.agents.adk import models as llm
from supplier_risk.domain.brief import reconcile
from supplier_risk.interfaces.cli.main import main as cli_main
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.reporting_agent import build_reporting_agent
from supplier_risk.adapters.agents.adk.record_evidence import load_run, save_run, validate_evidence
from supplier_risk.adapters.agents.adk.grounding import (
    GROUNDING_PREFIX,
    annotate_content,
    source_id_for,
    sources_from_metadata,
)
from supplier_risk.adapters.sources.csv.supplier_source import load_rows
from supplier_risk.domain.policy.text import dates_in_text, duty_rates_in_text
from supplier_risk.application.assessments import AgentFactories, build_jobs, run_assessment

AS_OF = date(2026, 11, 29)
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC123"
SRC = source_id_for(REDIRECT)


@pytest.fixture(autouse=True)
def no_live_gemini(monkeypatch):
    async def boom(self, llm_request, stream=False):
        raise AssertionError("a test tried to call live Gemini")
        yield  # pragma: no cover

    monkeypatch.setattr(Gemini, "generate_content_async", boom)


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    return tmp_path


# --- Fake models -----------------------------------------------------------------------------


class Tracker:
    def __init__(self):
        self.active = 0
        self.peak = 0
        self.calls: list[str] = []


class ScriptedLlm(BaseLlm):
    """Returns whatever `script(request)` builds; sleeps briefly to expose concurrency."""

    model: str = "gemini-fake"
    script: Callable[[LlmRequest], LlmResponse]
    tracker: Tracker | None = None
    label: str = ""

    model_config = {"arbitrary_types_allowed": True}

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        # A call is "active" until its response arrives, not while the caller handles it.
        t = self.tracker
        if t:
            t.calls.append(self.label)
            t.active += 1
            t.peak = max(t.peak, t.active)
        try:
            await asyncio.sleep(0.01)
            response = self.script(llm_request)
        finally:
            if t:
                t.active -= 1
        yield response


def _call(name: str, **args) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(name=name, args=args))]))


def _text(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def _last_response(req: LlmRequest) -> types.FunctionResponse | None:
    for content in reversed(req.contents):
        for p in content.parts or []:
            if p.function_response:
                return p.function_response
        if content.role == "user" and any(p.text for p in content.parts or []):
            return None
    return None


SEARCH_LINES = [
    "[published 2026-11-20] Protests in Taipei disrupted the capital, officials said.",
    "[event 2026-11-25] Berthing waits at Kaohsiung and Keelung rose to three days.",
    "[published 2026-11-20] India's duty on HS 851762 rises to 15% effective January 1, 2027.",
    "[published 2026-11-20] Current customs duty on HS 851762 is 5% for imports into India.",
    "[published 2026-11-10] Taiwan added licence rules for optical transceivers on November 10, 2026.",
    "[event 2026-11-25] Keelung port remains severely congested with yard density near 95%.",
]
SEARCH_TEXT = "\n".join(SEARCH_LINES)


def search_script(req: LlmRequest) -> LlmResponse:
    text, supports, offset = SEARCH_TEXT, [], 0
    for line in SEARCH_LINES:  # one support per line; the segment skips the [date] prefix like Google's do
        fact_start = offset + len(line.split("] ", 1)[0].encode()) + 2
        end = offset + len(line.encode())
        supports.append(types.GroundingSupport(
            segment=types.Segment(start_index=fact_start, end_index=end, text=line.split("] ", 1)[1]),
            grounding_chunk_indices=[0]))
        offset = end + 1
    gm = types.GroundingMetadata(
        grounding_chunks=[types.GroundingChunk(web=types.GroundingChunkWeb(uri=REDIRECT, title="reuters.com"))],
        grounding_supports=supports,
    )
    resp = _text(text)
    resp.grounding_metadata = gm
    return resp


def _prompt(req: LlmRequest) -> str:
    return " ".join(p.text or "" for c in req.contents for p in c.parts or [] if c.role == "user")


def _run_signals(req: LlmRequest) -> set[str]:
    m = re.search(r"Signals for this run: ([A-Z0-9, ]+)\.", _prompt(req))
    return {x.strip() for x in m.group(1).split(",")} if m else set()


def _key_name(req: LlmRequest) -> str:
    m = re.search(r"(?:Origin country|Shipping lane|Origin port|HS code): ([^.(]+)", _prompt(req))
    return m.group(1).strip() if m else "this key"


def evidence_script(record_args: list[dict]) -> Callable[[LlmRequest], LlmResponse]:
    """search once -> record the items this run covers (citing the src id it saw) -> finish."""

    def script(req: LlmRequest) -> LlmResponse:
        last = _last_response(req)
        if last is None:
            return _call("search_agent", request="latest news")
        todo = [a for a in record_args if a["signal_id"] in _run_signals(req)]
        if last.name == "search_agent" and todo:
            ids = re.findall(r"src-[0-9a-f]{6}", json.dumps(last.response))
            assert ids, "search results reached the agent without source ids"
            rationale = f"The source describes current conditions for {_key_name(req)}."
            return LlmResponse(content=types.Content(role="model", parts=[
                types.Part(function_call=types.FunctionCall(name="record_evidence", args={
                    "rationale": rationale, **a, "source": a.get("source", ids[0])}))
                for a in todo]))
        return _text("Done.")

    return script


def report_script(req: LlmRequest) -> LlmResponse:
    summary = req.config.system_instruction
    summary = summary if isinstance(summary, str) else json.dumps(str(summary))
    ids = re.findall(r'"top_risk_ids": \[([^\]]*)\]', summary)
    top = re.findall(r"SUP-\d{3}", ids[0]) if ids else []
    draft = BriefDraft(headline="Two suppliers need attention.", top_risks=[
        RiskNarrative(supplier_id=s, why_it_matters="Go-live at risk.", mitigation="Expedite.",
                      owner_role="Logistics lead") for s in top])
    return _text(draft.model_dump_json())


G1_RECORD = {"signal_id": "G1", "level": "high", "evidence_date": "2026-11-20", "date_basis": "published",
             "quote": "Protests in Taipei disrupted the capital, officials said."}
L1_RECORD = {"signal_id": "L1", "level": "medium", "evidence_date": "2026-11-25", "date_basis": "event",
             "quote": "Berthing waits at Kaohsiung and Keelung rose to three days."}


def factories(tracker: Tracker | None = None, geo_records=None, logi_records=None) -> AgentFactories:
    geo_records = geo_records or [G1_RECORD]
    logi_records = logi_records or [L1_RECORD]

    def fake(script, label):
        return ScriptedLlm(script=script, tracker=tracker, label=label)

    return AgentFactories(
        geo_tariff=lambda: build_geo_tariff_agent(fake(evidence_script(geo_records), "geo"),
                                                  fake(search_script, "search")),
        logistics=lambda: build_logistics_agent(fake(evidence_script(logi_records), "logistics"),
                                                fake(search_script, "search")),
        reporting=lambda: build_reporting_agent(fake(report_script, "report")),
    )


def rows(*ids: str) -> list[dict]:
    return [r for r in load_rows() if r["supplier_id"] in ids]


def shared_key_rows() -> list[dict]:
    """SUP-001 and a copy of it under another id: same geo key and logistics key."""
    a = rows("SUP-001")[0]
    b = {**a, "supplier_id": "SUP-101", "supplier_name": "Twin Supplier"}
    return [a, b]


# --- Dedupe -----------------------------------------------------------------------------------------


def test_jobs_follow_each_signals_natural_grain():
    jobs = {j.scope: j for j in build_jobs(rows("SUP-001", "SUP-002"), AS_OF)}  # both from Taiwan
    assert sorted(jobs) == [
        "country_item|Taiwan|GPU servers", "country_item|Taiwan|optical transceivers",
        "country|Taiwan",
        "lane|Taiwan → India", "lane|Taiwan → United States",
        "port|Kaohsiung", "port|Keelung",
        "tariff|847150|Taiwan|United States", "tariff|851762|Taiwan|India",
    ]
    g1 = jobs["country|Taiwan"]
    assert g1.signals == ("G1",) and g1.agent == "geo"
    assert [m["supplier_id"] for m in g1.rows] == ["SUP-001", "SUP-002"]
    assert jobs["lane|Taiwan → India"].signals == ("G3", "L2")
    assert jobs["lane|Taiwan → India"].agent == "logistics"
    assert jobs["tariff|851762|Taiwan|India"].signals == ("T1", "T2")
    assert "Signals for this run: T1, T2." in jobs["tariff|851762|Taiwan|India"].prompt


def test_all_eight_suppliers_run_counts():
    jobs = build_jobs(load_rows(), AS_OF)
    per_grain = {}
    for j in jobs:
        per_grain[j.scope.split("|")[0]] = per_grain.get(j.scope.split("|")[0], 0) + 1
    assert per_grain == {"country": 7, "country_item": 8, "tariff": 8, "lane": 8, "port": 8}
    assert len(jobs) == 39
    assert sum(len(j.signals) for j in jobs) == 55  # (signal, key) scopes


# --- End to end through the ADK Runner --------------------------------------------------------------


def test_workflow_end_to_end_with_fake_models(runs_dir):
    tracker = Tracker()
    run = asyncio.run(run_assessment(shared_key_rows(), AS_OF, run_id="t1",
                                     factories=factories(tracker), progress=lambda _: None))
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

    save_run(run)
    assert load_run("t1") == run


def test_both_taiwan_suppliers_get_the_identical_g1_record(runs_dir):
    tracker = Tracker()
    run = asyncio.run(run_assessment(rows("SUP-001", "SUP-002"), AS_OF, run_id="tw",
                                     factories=factories(tracker), progress=lambda _: None))
    g1 = {e.supplier_id: e for e in run.evidence if e.signal_id == "G1"}
    assert set(g1) == {"SUP-001", "SUP-002"}
    a, b = (g1[k].model_dump(exclude={"supplier_id"}) for k in ("SUP-001", "SUP-002"))
    assert a == b  # same record: id, quote, source, dates, scope, not just the same level
    assert a["record_id"] and a["scope"] == "country|Taiwan"
    assert tracker.calls.count("geo") >= 1
    # One G1 search for Taiwan, though the suppliers differ in item, HS code, port and lane.
    assert sum(1 for j in build_jobs(rows("SUP-001", "SUP-002"), AS_OF) if "G1" in j.signals) == 1


def test_model_text_url_is_rejected_and_fan_out_verifies_uris(runs_dir):
    records = [{"signal_id": "G2", "level": "medium", "evidence_date": "2026-11-10", "date_basis": "published",
                "quote": "On November 10, 2026 new licence rules covered transceivers",
                "source": "https://example.org/made-up"}]
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="t2",
                                     factories=factories(geo_records=records), progress=lambda _: None))
    assert not [e for e in run.evidence if e.signal_id == "G2"]  # no grounded line holds the quote

    from supplier_risk.application.assessments import ScopeJob, ScopeResult, fan_out
    rec = {"record_id": "r1", "signal_id": "G2", "level": "medium", "quote": "q", "source": "https://x.example/a",
           "evidence_date": "2026-11-10", "retrieved_at": "2026-11-29T00:00:00Z"}
    job = ScopeJob("geo", "country_item|Taiwan|optical transceivers", ("G2",), "", rows("SUP-002"))
    assert fan_out(ScopeResult(job, [rec]), set())[0].source_verified is False
    assert fan_out(ScopeResult(job, [rec]), {"https://x.example/a"})[0].source_verified is True


def test_scope_runs_are_serialized(runs_dir):
    tracker = Tracker()
    asyncio.run(run_assessment(load_rows(), AS_OF, run_id="t3", factories=factories(tracker),
                               progress=lambda _: None))
    assert tracker.peak == 1  # search concurrency 1: one key run (and so one model call) at a time
    assert tracker.calls.count("search") == 39


def test_failed_scope_leaves_signals_missing(runs_dir):
    f = factories()
    f.geo_tariff = lambda: (_ for _ in ()).throw(RuntimeError("quota"))
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="t4", factories=f,
                                     progress=lambda _: None))
    assert any("quota" in e for e in run.errors)
    s = run.scores[0]
    geo = next(a for a in s.areas if a.area == "Geopolitical")
    assert geo.status == "INSUFFICIENT_DATA" and s.needs_review


def test_reporting_failure_still_renders_engine_brief(runs_dir):
    f = factories()
    f.reporting = lambda: build_reporting_agent(ScriptedLlm(script=lambda r: _text("not json")))
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="t5", factories=f,
                                     progress=lambda _: None))
    assert any(e.startswith("reporting_agent") for e in run.errors)
    assert "## Top 3 risks" in run.brief_markdown and "Engine drivers:" in run.brief_markdown
    assert "the reporting agent failed" in run.brief_markdown and "drafted by" not in run.brief_markdown


# --- record_evidence validation ------------------------------------------------------------------------


SNIPPET = "Published November 20, 2026: protests disrupted the capital, officials said."
STATE = {"as_of": "2026-11-29", "scope": "country|Taiwan",
         GROUNDING_PREFIX + SRC: {"source_id": SRC, "uri": REDIRECT, "title": "reuters.com",
                                  "domain": "reuters.com", "snippets": [SNIPPET]}}
GOOD = dict(signal_id="G1", source=SRC, evidence_date="2026-11-20", date_basis="published",
            quote="protests disrupted the capital", level="high",
            rationale="Protests in Taiwan's capital show political tension in the origin country.")
T1_STATE = {**STATE, "scope": "tariff|851762|Taiwan|India"}
INDIA_QUOTE = ("some specific items may attract a 0% BCD, other general apparatus under 8517.62.90 "
               "may attract a 20% BCD, with IGST at 18%")
T1_GOOD = dict(signal_id="T1", source=SRC, evidence_date="2026-11-20", date_basis="published",
               quote=INDIA_QUOTE, value=20.0, value_basis="range_max",
               rationale="India's duty on HS 851762 from Taiwan ranges up to 20% BCD across sub-codes.")


def check(agent="geo_tariff_agent", state=None, base=None, raw=False, **over):
    """Validate GOOD (or base) with overrides. Unless raw=True, the quote gets its own search line
    dated November 20, 2026, as real search output would carry it."""
    args = {**(base or GOOD), **over}
    state = dict(state or STATE)
    key = GROUNDING_PREFIX + SRC
    if not raw and key in state and args.get("quote"):
        line = f"[published 2026-11-20] Published November 20, 2026: {args['quote']}"
        state[key] = {**state[key], "snippets": [*state[key].get("snippets", []), line]}
    return validate_evidence(agent, state, args)


def test_valid_record_resolves_grounding_source():
    rec, err = check()
    assert err is None
    assert rec["source"] == REDIRECT and rec["source_verified"] and rec["source_domain"] == "reuters.com"
    assert rec["date_basis"] == "published" and rec["rationale"].startswith("Protests in Taiwan")
    assert check(source=f"[{SRC}]")[1] is None


@pytest.mark.parametrize("over, msg", [
    ({"source": ""}, "source is required"),
    ({"source": "src-000000"}, "unknown source id"),
    ({"source": "reuters"}, "source must be"),
    ({"evidence_date": "Nov 20 2026"}, "YYYY-MM-DD or null"),
    ({"evidence_date": "2026-12-01", "quote": "On December 1, 2026 protests began"}, "after the assessment date"),
    ({"quote": ""}, "quote is required"),
    ({"quote": " ".join(["word"] * 26)}, "max is 25"),
    ({"level": "moderate"}, "needs level in"),
    ({"level": None}, "needs level in"),
    ({"value": 3.0}, "pass level, not value"),
    ({"value_basis": "exact"}, "pass level, not value"),
    ({"signal_id": "S1"}, "comes from the CSV"),
    ({"signal_id": "L1"}, "may only record"),
    ({"signal_id": "Z9"}, "unknown signal_id"),
    ({"level": "low", "quote": "No news found about unrest"}, "'no news found' is not evidence"),
    ({"level": "low", "quote": "We could not find any reports"}, "'no news found' is not evidence"),
    ({"level": "low", "source": "https://example.org/x", "quote": "On November 20, 2026 Taipei was calm"},
     "copied from one search result line"),  # a model-typed URL has no grounded line, so no low (or anything)
    ({"level": "low", "evidence_date": None}, "level 'low' needs a dated source"),
    ({"rationale": ""}, "rationale is required"),
    ({"rationale": "Elections happened somewhere and tension rose."}, "name it (Taiwan)"),
    ({"rationale": " ".join(["Taiwan"] * 41)}, "at most 40 words"),
    ({"date_basis": None}, "date_basis must be one of"),
    ({"date_basis": "guessed"}, "date_basis must be one of"),
])
def test_record_evidence_rejects(over, msg):
    rec, err = check(**over)
    assert rec is None and msg in err


def test_dated_low_with_grounded_source_is_allowed():
    rec, err = check(level="low", quote="Port authority reports normal operations this week")
    assert err is None and rec["level"] == "low"


# Dates must come from the source text.

def test_date_not_in_text_is_rejected():
    rec, err = check(evidence_date="2026-11-29")  # e.g. the model filled in today
    assert rec is None
    assert "2026-11-29 is not written in the quote or its search line" in err
    assert "dates found there: 2026-11-20" in err


def test_date_in_quote_is_accepted():
    state = {**STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "snippets": [
        "[undated] On 28 Nov 2026 Taiwan saw large protests"]}}
    rec, err = check(state=state, raw=True, quote="On 28 Nov 2026 Taiwan saw large protests",
                     evidence_date="2026-11-28", date_basis="event")
    assert err is None and rec["date_basis"] == "event"


def test_date_must_be_in_the_quotes_own_line():
    state = {**STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "snippets": [
        "[published 2026-11-20] Markets in Taipei were calm.", "[undated] Protests disrupted the capital."]}}
    rec, err = check(state=state, raw=True, quote="Protests disrupted the capital")
    assert rec is None and "not written in the quote or its search line" in err


def test_null_date_is_recorded_and_stale():
    from supplier_risk.domain.models import Evidence
    from supplier_risk.domain.scoring import score_signal
    from supplier_risk.domain.signals import SIGNALS
    rec, err = check(evidence_date=None, date_basis="published")
    assert err is None and rec["evidence_date"] is None and rec["date_basis"] is None
    ev = Evidence(supplier_id="SUP-002", retrieved_at="2026-11-29T00:00:00Z",
                  **{k: rec[k] for k in ("signal_id", "level", "quote", "source", "evidence_date", "rationale")})
    s = score_signal(SIGNALS["G1"], ev, AS_OF)
    assert s.status == "stale" and s.score is None and s.reason == "no publish date"


@pytest.mark.parametrize("text, expected", [
    ("Taiwan held elections on November 28, 2026.", date(2026, 11, 28)),
    ("Published 28 Nov 2026 by the ministry", date(2026, 11, 28)),
    ("Updated 2026-11-28", date(2026, 11, 28)),
    ("Nov. 28 2026: talks stalled", date(2026, 11, 28)),
    ("on the 28th November, 2026", date(2026, 11, 28)),
    ("Sept 3, 2026", date(2026, 9, 3)),
])
def test_common_date_formats_are_found(text, expected):
    assert dates_in_text(text) == {expected}


def test_no_date_in_text():
    assert dates_in_text("Last week, ports reopened; February was quiet.") == set()


# T1 must be quoted, not calculated.

def test_t1_value_not_in_quote_is_rejected():
    rec, err = check(state=T1_STATE, base=T1_GOOD, value=43.96, value_basis="exact")  # a computed landed rate
    assert rec is None and "does not appear in the quote" in err and "never calculate" in err


def test_t1_vat_gst_igst_rate_is_rejected():
    rec, err = check(state=T1_STATE, base=T1_GOOD, value=18.0, value_basis="exact")
    assert rec is None and "VAT/GST/IGST" in err


def test_t1_range_is_recorded_as_range_max():
    rec, err = check(state=T1_STATE, base=T1_GOOD)
    assert err is None and rec["value"] == 20.0 and rec["value_basis"] == "range_max"


def test_t1_range_max_must_be_the_highest_duty_rate():
    rec, err = check(state=T1_STATE, base=T1_GOOD, value=0.0)
    assert rec is None and "highest duty rate (20.0%)" in err


def test_t1_exact_rate_and_basis_rules():
    exact = dict(quote="Basic customs duty on HS 851762 from Taiwan is 7.5%", value=7.5, value_basis="exact")
    assert check(state=T1_STATE, base=T1_GOOD, **exact)[1] is None
    assert "range_max needs the quote to show a range" in check(
        state=T1_STATE, base=T1_GOOD, **{**exact, "value_basis": "range_max"})[1]
    assert "needs value_basis" in check(state=T1_STATE, base=T1_GOOD, value_basis=None)[1]
    assert "pass value" in check(state=T1_STATE, base=T1_GOOD, value=None, level="high")[1]
    assert "needs value" in check(state=T1_STATE, base=T1_GOOD, value=-1.0)[1]
    free = dict(quote="Servers under HS 851762 enter India duty-free under the ITA", value=0.0, value_basis="exact")
    assert check(state=T1_STATE, base=T1_GOOD, **free)[1] is None


def test_duty_rates_in_text_separates_tax():
    duty, tax = duty_rates_in_text(INDIA_QUOTE)
    assert duty == {0.0, 20.0} and tax == {18.0}
    assert duty_rates_in_text("duty of 10% plus 18% GST and VAT at 5 percent") == ({10.0}, {18.0, 5.0})


# Rubric and rationale.

def test_every_categorical_signal_has_a_four_level_rubric_in_the_instructions():
    from supplier_risk.domain.signals import CATALOG, RUBRICS
    from supplier_risk.adapters.agents.adk.geo_tariff_agent import INSTRUCTION as GEO
    from supplier_risk.adapters.agents.adk.logistics_agent import INSTRUCTION as LOGI
    categorical = {s.id for s in CATALOG if s.kind == "categorical"}
    assert set(RUBRICS) == categorical
    for sid in categorical:
        assert list(RUBRICS[sid]) == ["low", "medium", "high", "severe"]
        text = GEO if sid in ("G1", "G2", "T2") else LOGI
        assert all(desc in text for desc in RUBRICS[sid].values())
    for text in (GEO, LOGI):
        assert "handling approximately 25% of global trade" in text  # G3 counter-example
        assert "forced vessels onto longer journeys" in text  # L2 counter-example
        assert "Generic background means don't record the signal" in text


def test_rationale_names_lane_or_hs_code():
    lane = {**STATE, "scope": "lane|Taiwan → India"}
    ok = dict(signal_id="G3", level="medium", rationale="Naval drills near the route from Taiwan raise risk.")
    assert check(agent="logistics_agent", state=lane, **ok)[1] is None
    assert "name it (Taiwan, India)" in check(agent="logistics_agent", state=lane,
                                               **{**ok, "rationale": "Shipping is generally slower."})[1]
    hs = check(state=T1_STATE, base=T1_GOOD, rationale="HS 8517.62 duty runs up to 20% across sub-codes.")
    assert hs[1] is None


# Effective dates.

def test_effective_date_recorded_separately_from_publish_date():
    rec, err = check(signal_id="T2", quote="Duties on servers rise to 15% effective January 1, 2027",
                     effective_date="2027-01-01")
    assert err is None
    assert rec["evidence_date"] == "2026-11-20" and rec["effective_date"] == "2027-01-01"  # future is fine
    rec, err = check()
    assert err is None and rec["effective_date"] is None  # optional when the source states none


@pytest.mark.parametrize("quote", [
    "Duties on servers rise to 15% effective January 1, 2027",
    "The new rate takes effect on 2027-01-01 for HS 851762",
    "Tariff increase applies from 1 March next year",
])
def test_t2_needs_effective_date_when_quote_states_one(quote):
    rec, err = check(signal_id="T2", quote=quote)
    assert rec is None and "pass it as effective_date" in err


def test_t2_without_stated_date_needs_no_effective_date():
    assert check(signal_id="T2", quote="Officials are reviewing tariffs on Taiwanese electronics")[1] is None


def test_bad_effective_date_rejected():
    assert "effective_date must be YYYY-MM-DD or null" in check(effective_date="next January")[1]


def test_brief_shows_effective_date_basis_and_rationale(runs_dir):
    records = [{"signal_id": "T2", "level": "high", "evidence_date": "2026-11-20", "date_basis": "published",
                "effective_date": "2027-01-01", "quote": "duty on HS 851762 rises to 15% effective January 1, 2027"},
               {"signal_id": "T1", "value": 5.0, "value_basis": "exact", "evidence_date": "2026-11-20",
                "date_basis": "published", "quote": "Current customs duty on HS 851762 is 5%"}]
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="eff",
                                     factories=factories(geo_records=records), progress=lambda _: None))
    t2 = next(e for e in run.evidence if e.signal_id == "T2")
    assert str(t2.effective_date) == "2027-01-01" and str(t2.evidence_date) == "2026-11-20"
    assert t2.date_basis == "published" and t2.rationale
    assert "published 2026-11-20, effective 2027-01-01" in run.brief_markdown
    assert "_The source describes current conditions for 851762._" in run.brief_markdown
    assert run.stats["agent_runs"] == 6 and run.stats["model_calls"] == 0  # fakes bypass ManagedGemini


def test_agents_limited_to_their_signals():
    lane = {**STATE, "scope": "lane|Taiwan → India"}
    assert check(agent="logistics_agent", state=lane, signal_id="L2")[1] is None
    assert check(agent="logistics_agent", state=lane, signal_id="G3")[1] is None
    assert "may only record" in check(agent="logistics_agent", signal_id="G1")[1]
    assert "may only record" in check(agent="geo_tariff_agent", signal_id="G3")[1]


def test_run_signals_restrict_what_a_run_records():
    state = {**STATE, "signals": ["G1"]}
    assert check(state=state)[1] is None
    assert "this run covers only ['G1']" in check(state=state, signal_id="G2")[1]


# --- Grounding annotation ---------------------------------------------------------------------------------


def test_markers_use_utf8_byte_offsets():
    text = "Grève au port — délais. Second fact."
    first = "Grève au port — délais."
    gm = types.GroundingMetadata(
        grounding_chunks=[types.GroundingChunk(web=types.GroundingChunkWeb(uri=REDIRECT, title="lemonde.fr")),
                          types.GroundingChunk(web=types.GroundingChunkWeb(uri="https://b.example/x", title="B"))],
        grounding_supports=[
            types.GroundingSupport(segment=types.Segment(end_index=len(first.encode())), grounding_chunk_indices=[0]),
            types.GroundingSupport(segment=types.Segment(end_index=len(text.encode())), grounding_chunk_indices=[1]),
        ])
    sources = sources_from_metadata(gm)
    assert sources[0].snippets == [] and sources[1].snippets == []  # these supports carry no segment text
    out = annotate_content(types.Content(role="model", parts=[types.Part(text=text)]), gm, sources)
    joined = "".join(p.text for p in out.parts)
    assert joined.startswith(f"{first} [{SRC}] Second fact. [{source_id_for('https://b.example/x')}]")
    assert f"[{SRC}] lemonde.fr (lemonde.fr)" in joined
    assert sources[1].domain == "b.example"


# --- Engine wins ---------------------------------------------------------------------------------------------


def _scored(*ids):
    from supplier_risk.domain.scoring import rank_suppliers
    from supplier_risk.domain.csv_signals import derive_csv_evidence
    from supplier_risk.adapters.sources.csv.supplier_source import to_ref
    r = rows(*ids)
    from datetime import datetime, timezone
    ev = [e for x in r for e in derive_csv_evidence(x, AS_OF, datetime(2026, 11, 29, tzinfo=timezone.utc))]
    return rank_suppliers([to_ref(x) for x in r], ev, AS_OF)


def test_reconcile_replaces_contradicting_narrative():
    scores = _scored("SUP-001", "SUP-005", "SUP-008")  # Critical, High, Medium
    draft = BriefDraft(headline="h", top_risks=[
        RiskNarrative(supplier_id="SUP-001", why_it_matters="It is rated low and has a score of 12.",
                      mitigation="m", owner_role="o"),
        RiskNarrative(supplier_id="SUP-005", why_it_matters="Float is only 8 days.", mitigation="m", owner_role="o"),
        RiskNarrative(supplier_id="SUP-999", why_it_matters="x", mitigation="m", owner_role="o"),
    ])
    narratives, warnings = reconcile(draft, scores)
    assert [n.supplier_id for n in narratives] == ["SUP-001", "SUP-005", "SUP-008"]
    assert narratives[0].why_it_matters.startswith("Engine drivers:")
    assert narratives[1].why_it_matters == "Float is only 8 days."
    assert any("SUP-001 narrative contradicted" in w for w in warnings)
    assert any("SUP-999" in w for w in warnings)
    assert any("no narrative for SUP-008" in w for w in warnings)


# --- Model wrapper: concurrency, retry, fallback ------------------------------------------------------------------


def test_managed_gemini_caps_concurrency_and_falls_back(monkeypatch):
    seen: list[str] = []
    t = Tracker()

    async def fake(self, llm_request, stream=False):
        seen.append(llm_request.model)
        t.active += 1
        t.peak = max(t.peak, t.active)
        await asyncio.sleep(0.01)
        t.active -= 1
        if llm_request.model == config.MODEL_REPORT:
            raise RuntimeError("404 preview model unavailable")
        yield _text("ok")

    monkeypatch.setattr(Gemini, "generate_content_async", fake)

    async def go():
        fast = llm.fast_model()
        report = llm.report_model()

        async def one(m):
            req = LlmRequest(model=m.model, contents=[types.Content(role="user", parts=[types.Part(text="hi")])])
            return [r async for r in m.generate_content_async(req)]

        return await asyncio.gather(*(one(fast) for _ in range(5)), one(report))

    results = asyncio.run(go())
    assert t.peak == config.MAX_CONCURRENT_MODEL_CALLS == 2
    assert all(r[0].content.parts[0].text == "ok" for r in results)
    assert seen.count(config.MODEL_REPORT) == 1 and seen[-1] == config.MODEL_FAST


def test_models_from_config():
    m = llm.fast_model()
    assert m.model == config.MODEL_FAST and m.retry_options is None  # retries live in ManagedGemini
    r = llm.report_model()
    assert r.model == config.MODEL_REPORT and r.fallback_model == config.MODEL_FAST
    assert not any(x.startswith("gemini-2.5") for x in (config.MODEL_FAST, config.MODEL_REPORT))


def _api_error(code: int, message: str) -> errors.APIError:
    status = {403: "PERMISSION_DENIED", 429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}[code]
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": message, "status": status}})


BILLING_403 = "Access requires an eligible paid billing account in a supported region, subject to our terms."


def _flaky(monkeypatch, failures: dict[str, list[Exception]]):
    """Patch Gemini so each model raises its queued errors in order, then answers 'ok'."""
    seen: list[str] = []
    sleeps: list[float] = []

    async def fake(self, llm_request, stream=False):
        seen.append(llm_request.model)
        queue = failures.get(llm_request.model, [])
        if queue:
            raise queue.pop(0)
        yield _text(f"ok from {llm_request.model}")

    async def no_wait(d):
        sleeps.append(d)

    monkeypatch.setattr(Gemini, "generate_content_async", fake)
    monkeypatch.setattr(llm, "_sleep", no_wait)
    monkeypatch.setattr(llm, "_jitter", lambda lo, hi: 1.0)
    return seen, sleeps


def _ask(model) -> str:
    async def go():
        req = LlmRequest(model=model.model, contents=[types.Content(role="user", parts=[types.Part(text="hi")])])
        return [r async for r in model.generate_content_async(req)]
    return asyncio.run(go())[0].content.parts[0].text


def test_billing_403_is_retried_with_backoff(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(403, BILLING_403)] * 2})
    before = llm.STATS.snapshot()
    assert _ask(llm.fast_model()) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_FAST] * 3 and sleeps == [2.0, 4.0]
    assert llm.STATS.since(before) == {"model_calls": 3, "retries": 2, "fallbacks": 0}


def test_429_and_503_are_retried(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota"), _api_error(503, "busy")]})
    assert _ask(llm.fast_model()).startswith("ok")
    assert len(seen) == 3 and sleeps == [5.0, 4.0]  # 429 uses the long schedule, 503 the short one


def test_429_backs_off_5_10_20_40_60_then_gives_up(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota")] * 6})
    with pytest.raises(errors.ClientError):
        _ask(llm.fast_model())
    assert sleeps == [5.0, 10.0, 20.0, 40.0, 60.0] and len(seen) == 6


def test_429_recovers_within_the_schedule(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota")] * 4})
    assert _ask(llm.fast_model()).startswith("ok")
    assert sleeps == [5.0, 10.0, 20.0, 40.0]


def test_backoff_has_jitter(monkeypatch):
    monkeypatch.setattr(llm, "_jitter", lambda lo, hi: hi)
    assert llm.jittered(10.0) == pytest.approx(12.0)
    monkeypatch.setattr(llm, "_jitter", lambda lo, hi: lo)
    assert llm.jittered(10.0) == pytest.approx(8.0)


def test_other_403_fails_immediately(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(403, "Permission denied on resource")]})
    with pytest.raises(errors.ClientError):
        _ask(llm.fast_model())
    assert seen == [config.MODEL_FAST] and sleeps == []


def test_other_403_on_report_model_falls_back_at_once(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_REPORT: [_api_error(403, "Permission denied")]})
    assert _ask(llm.report_model()) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_REPORT, config.MODEL_FAST] and sleeps == []


def test_billing_403_exhausts_retries_then_falls_back(monkeypatch):
    seen, sleeps = _flaky(monkeypatch, {config.MODEL_REPORT: [_api_error(403, BILLING_403)] * 3})
    before = llm.STATS.snapshot()
    assert _ask(llm.report_model()) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_REPORT] * 3 + [config.MODEL_FAST] and sleeps == [2.0, 4.0]
    assert llm.STATS.since(before) == {"model_calls": 4, "retries": 2, "fallbacks": 1}


# --- Replay CLI -----------------------------------------------------------------------------------------------------


def test_cli_replay_identical_without_gemini(runs_dir, capsys):
    run = asyncio.run(run_assessment(shared_key_rows(), AS_OF, run_id="t6",
                                     factories=factories(), progress=lambda _: None))
    save_run(run)
    cli_main(["--replay", "t6"])  # the autouse fixture fails the test if Gemini is called
    captured = capsys.readouterr()
    assert "scores identical to the saved run" in captured.err
    assert "| 1 | SUP-" in captured.out and "# Executive brief" in captured.out


# --- P2.4: one quote per signal, key named, explicit low, source tiers ------------------------------


TW_STATE = {**STATE, "key_terms": ["Taiwan", "Taiwanese", "Taipei", "ROC"]}


def test_quote_already_recorded_for_another_signal_is_rejected():
    state = {**STATE, "evidence:abc": {"signal_id": "L2", "quote": "Protests disrupted the CAPITAL!"}}
    rec, err = check(state=state)  # same words as GOOD's quote, different case and punctuation
    assert rec is None and "already recorded for L2" in err and "only one signal" in err


def test_quote_reused_across_runs_is_dropped_with_warning(runs_dir):
    shared = {"evidence_date": "2026-11-20", "date_basis": "published",
              "quote": "Protests in Taipei disrupted the capital, officials said."}
    run = asyncio.run(run_assessment(
        rows("SUP-002"), AS_OF, run_id="dup",
        factories=factories(geo_records=[{"signal_id": "G1", "level": "high", **shared},
                                         {"signal_id": "G2", "level": "medium", **shared}]),
        progress=lambda _: None))
    sigs = sorted({e.signal_id for e in run.evidence if not e.source.startswith("csv:")})
    assert "G1" in sigs and "G2" not in sigs
    assert any(w.startswith("dropped G2 for country_item|Taiwan|optical transceivers") for w in run.warnings)


def test_key_must_be_named_in_the_quotes_own_line():
    lines = ["[published 2026-11-20] Protests disrupted the capital, officials said.",
             "[published 2026-11-20] Taiwan's central bank held rates."]
    state = {**TW_STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "snippets": lines}}
    rec, err = check(state=state, raw=True, quote="Protests disrupted the capital")
    assert rec is None and "own search line doesn't name the key" in err  # Taiwan is only in another line
    named = {**state, GROUNDING_PREFIX + SRC: {**state[GROUNDING_PREFIX + SRC], "snippets": [
        "[published 2026-11-20] Protests in Taipei disrupted the capital."]}}
    assert check(state=named, raw=True, quote="Protests in Taipei disrupted the capital")[1] is None  # alias in its line


def test_quote_must_come_from_a_search_line():
    rec, err = check(raw=True, quote="Unrest spread across Taiwan overnight")
    assert rec is None and "copied from one search result line" in err


def test_ellipsis_fragments_must_share_one_line():
    lines = ["[published 2026-11-20] Protests in Taipei disrupted the capital, officials said on Friday.",
             "[published 2026-11-20] Police closed roads near the port."]
    state = {**TW_STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "snippets": lines}}
    assert check(state=state, raw=True, quote="Protests in Taipei ... officials said")[1] is None
    rec, err = check(state=state, raw=True, quote="Protests in Taipei ... closed roads near the port")
    assert rec is None and "copied from one search result line" in err


def test_src_markers_are_stripped_from_quotes():
    state = {**TW_STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "snippets": [
        "[published 2026-11-20] Protests in Taipei disrupted the capital."]}}
    rec, err = check(state=state, raw=True, quote=f"Protests in Taipei disrupted the capital. [{SRC}]")
    assert err is None and rec["quote"] == "Protests in Taipei disrupted the capital."


def _lane_job():
    from supplier_risk.application.assessments import build_jobs
    return next(j for j in build_jobs(rows("SUP-002"), AS_OF) if j.scope == "lane|Taiwan → India")


def test_lane_terms_come_from_the_route_table():
    lane = _lane_job()
    for place in ["Keelung", "Kaohsiung", "Taiwan Strait", "South China Sea", "Singapore", "Strait of Malacca",
                  "Bay of Bengal", "Chennai", "Nhava Sheva", "India", "Taiwanese"]:
        assert place in lane.terms
    for off_route in ["Red Sea", "Suez", "Suez Canal", "Strait of Hormuz", "Hormuz", "Black Sea", "Panama Canal"]:
        assert off_route not in lane.terms


def test_route_table_covers_every_sample_lane():
    from supplier_risk.adapters.sources.csv.supplier_source import lane_for
    lanes = {(r["origin_country"], r["destination_country"]) for r in load_rows()}
    assert len(lanes) == 8 and lanes <= set(config.LANE_ROUTES)
    ports = {(r["origin_country"], r["destination_country"]): r["origin_port"] for r in load_rows()}
    for (origin, dest), places in config.LANE_ROUTES.items():
        assert origin in places and dest in places and ports[(origin, dest)] in places
        assert not {"Red Sea", "Suez Canal", "Strait of Hormuz"} & set(places)


# The two quotes that slipped through on 2026-11-30, with their real search lines.
INTRO = ("As of November 2026, the maritime route between Taiwan and India continues to operate despite "
         "significant global shipping disruptions caused by conflicts in the Middle East and pressures on major chokepoints.")
G3_LINE = ("* [published 2026-11-26] UNCTAD reports that global maritime trade faces zero growth in 2026 due to "
           "simultaneous pressures on four critical chokepoints: the Strait of Hormuz, the Red Sea and Suez Canal, "
           "the Black Sea, and the Panama Canal.")
L2_LINE = ("* [published 2026-11-28] Disruptions to these strategic chokepoints have forced vessels onto longer, "
           "costlier voyages, resulting in increased transit times, higher fuel costs, and freight rate volatility.")
G3_QUOTE = ("global maritime trade faces zero growth in 2026 due to pressures on critical chokepoints: "
            "the Strait of Hormuz, the Red Sea and Suez Canal.")
L2_QUOTE = ("Disruptions to these strategic chokepoints have forced vessels onto longer, costlier voyages, "
            "resulting in increased transit times, higher fuel costs, and freight rate volatility.")


def _lane_state(lines: list[str], domain: str) -> dict:
    lane = _lane_job()
    return {**STATE, "scope": lane.scope, "key_terms": lane.terms, "signals": ["G3", "L2"],
            GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "domain": domain, "snippets": lines}}


G3_VERBATIM = ("maritime trade faces zero growth in 2026 due to simultaneous pressures on four "
               "critical chokepoints: the Strait of Hormuz, the Red Sea and Suez Canal")  # 24 words


@pytest.mark.parametrize("sid, level, quote, line, date, domain, reason", [
    # As recorded: the G3 quote isn't even verbatim ("simultaneous", "four" dropped).
    ("G3", "high", G3_QUOTE, G3_LINE, "2026-11-26", "un.org", "copied from one search result line"),
    # Copied word for word, it still names no place on the Taiwan → India route.
    ("G3", "high", G3_VERBATIM, G3_LINE, "2026-11-26", "un.org", "doesn't name a place on this lane's route"),
    ("L2", "medium", L2_QUOTE, L2_LINE, "2026-11-28", "unctad.org", "doesn't name a place on this lane's route"),
])
def test_todays_failing_g3_and_l2_quotes_are_rejected(sid, level, quote, line, date, domain, reason):
    rec, err = check(agent="logistics_agent", state=_lane_state([INTRO, line], domain), raw=True,
                     signal_id=sid, level=level, quote=quote, evidence_date=date,
                     rationale="The Taiwan to India route is exposed to chokepoint pressure.")
    assert rec is None and reason in err  # INTRO names Taiwan, but it isn't the quote's own line


def test_on_route_lane_quote_is_accepted():
    line = "* [published 2026-11-26] Naval drills in the Strait of Malacca slowed container traffic this week."
    rec, err = check(agent="logistics_agent", state=_lane_state([INTRO, line], "reuters.com"), raw=True,
                     signal_id="G3", level="medium", quote="Naval drills in the Strait of Malacca slowed container traffic",
                     evidence_date="2026-11-26", rationale="Drills on the Malacca leg affect Taiwan to India sailings.")
    assert err is None and rec["source_tier"] == 2


def test_aliases_and_case_rules():
    from supplier_risk.domain.policy.text import mentions_any
    assert mentions_any("ROK exporters expect delays", ["South Korea", "Korea", "ROK"]) == "ROK"
    assert mentions_any("rok music festival", ["ROK"]) is None  # short acronyms are case-sensitive
    assert mentions_any("GPUs ship late", ["GPU"]) == "GPU"
    assert mentions_any("new switches arrive", ["switch"]) == "switch"
    assert mentions_any("tariff on 8517.62.90 goods", ["851762", "8517.62"]) == "8517.62"
    assert mentions_any("the US Treasury said", ["US"]) == "US"
    assert mentions_any("let us know", ["US"]) is None


def test_quote_must_not_contain_date_labels():
    rec, err = check(quote="[event 2026-11-20] protests disrupted the capital")
    assert rec is None and "only source text" in err
    rec, err = check(quote="As of November 20, 2026 (date of the event), protests disrupted the capital")
    assert rec is None and "only source text" in err


def test_snippet_is_the_whole_bullet_line_including_date_label():
    resp = search_script(None)
    sources = sources_from_metadata(resp.grounding_metadata, [resp.content.parts[0].text])
    assert sources[0].snippets == SEARCH_LINES  # segments skip the prefix; snippets put it back


@pytest.mark.parametrize("sid, quote, ok", [
    ("T2", "Officials said the duty on HS 851762 will remain unchanged through 2027", True),
    ("T2", "India has no plans to revise duties on telecom equipment", True),
    ("T2", "Basic Customs Duty (0% to 20%)", False),  # current facts only
    ("L1", "Keelung port is operating normally with no delays", True),
    ("L1", "Keelung handled 1.2 million TEU this year", False),
    ("G1", "Taiwan remains stable after orderly elections", True),
])
def test_low_needs_normal_conditions_wording(sid, quote, ok):
    agent = "logistics_agent" if sid == "L1" else "geo_tariff_agent"
    rec, err = check(agent=agent, signal_id=sid, level="low", quote=quote)
    assert (err is None) == ok, err
    if not ok:
        assert "needs" in err and "not just a list of current facts" in err


def test_source_tiers_from_config():
    from supplier_risk.domain.sources import source_tier
    table = config.tier_table()
    assert source_tier("customs.gov.my", table) == 1
    assert source_tier("www.cbp.gov", table) == 1
    assert source_tier("unctad.org", table) == 1 and source_tier("www.wto.org", table) == 1
    assert source_tier("un.org", table) == 1 and source_tier("news.un.org", table) == 1
    assert source_tier("twport.com.tw", table) == 1 and source_tier("kh.twport.com.tw", table) == 1
    assert source_tier("motie.go.kr", table) == 1
    assert source_tier("www.reuters.com", table) == 2 and source_tier("asia.nikkei.com", table) == 2
    assert source_tier("economictimes.indiatimes.com", table) == 2
    assert source_tier("indiatimes.com", table) == 3  # only the Economic Times subdomain is tier 2
    assert source_tier("mindcast-ai.com", table) == 3 and source_tier(None, table) == 3


def _with_domain(domain: str) -> dict:
    return {**STATE, GROUNDING_PREFIX + SRC: {**STATE[GROUNDING_PREFIX + SRC], "domain": domain}}


def test_low_needs_tier_1_or_2_but_tier_3_can_support_higher_levels():
    calm = "Taipei remains calm and stable"
    rec, err = check(state=_with_domain("mindcast-ai.com"), level="low", quote=calm)
    assert rec is None and "tier 1 (official) or tier 2" in err and "tier 3" in err
    rec, err = check(state=_with_domain("mindcast-ai.com"), level="medium", quote=calm)
    assert err is None and rec["source_tier"] == 3
    rec, err = check(state=_with_domain("reuters.com"), level="low", quote=calm)
    assert err is None and rec["source_tier"] == 2


def test_engine_ignores_low_from_tier_3():
    from supplier_risk.domain.models import Evidence
    from supplier_risk.domain.scoring import score_signal
    from supplier_risk.domain.signals import SIGNALS
    base = dict(supplier_id="SUP-002", signal_id="L1", level="low", quote="Keelung operating normally",
                source="https://x.example", evidence_date=AS_OF, retrieved_at="2026-11-29T00:00:00Z")
    s3 = score_signal(SIGNALS["L1"], Evidence(**base, source_tier=3), AS_OF)
    s2 = score_signal(SIGNALS["L1"], Evidence(**base, source_tier=2), AS_OF)
    s3_high = score_signal(SIGNALS["L1"], Evidence(**{**base, "level": "high"}, source_tier=3), AS_OF)
    assert s3.status == "missing" and "tier 1 or 2" in s3.reason
    assert s2.status == "known" and s2.score == 10
    assert s3_high.status == "known" and s3_high.score == 70


def test_drivers_show_tier(runs_dir):
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="tier", factories=factories(),
                                     progress=lambda _: None))
    g1 = next(e for e in run.evidence if e.signal_id == "G1")
    assert g1.source_tier == 2  # reuters.com
    assert "✓ grounded, tier 2" in run.brief_markdown


# --- P2.6: resume, search cap, call log, standing-rule dates, tiers, anchors, brief fixes ------------


def _failing_geo(fail_scopes: set[str], tracker: Tracker | None = None):
    """Geo factory whose agent raises for the given scopes (by inspecting the prompt via a wrapper)."""
    good = factories(tracker)

    def make():
        agent = good.geo_tariff()
        original = agent.model.script  # ScriptedLlm

        def script(req):
            prompt = _prompt(req)
            if any(s.startswith("country|") and f"Origin country: {s.split('|')[1]}. Signals for this run: G1." in prompt
                   for s in fail_scopes):
                raise RuntimeError("429 RESOURCE_EXHAUSTED (fake)")
            return original(req)

        agent.model.script = script
        return agent
    return make


def test_resume_retries_only_failed_keys_and_merges(runs_dir):
    from supplier_risk.application.assessments import resume_assessment
    first = factories()
    first.geo_tariff = _failing_geo({"country|Taiwan"})
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="res", factories=first, progress=lambda _: None))
    assert run.failed_scopes == ["country|Taiwan"]
    assert not [e for e in run.evidence if e.signal_id == "G1"]
    g1_before = next(sig for a in run.scores[0].areas for sig in a.signals if sig.signal_id == "G1")
    assert g1_before.status == "missing"
    l1_ids = {e.record_id for e in run.evidence if e.signal_id == "L1"}

    tracker = Tracker()
    resumed = asyncio.run(resume_assessment(run, load_rows(), factories=factories(tracker), progress=lambda _: None))
    assert tracker.calls.count("search") == 1  # only the failed key was searched again
    assert resumed.failed_scopes == [] and not any(e.startswith("country|") for e in resumed.errors)
    g1 = [e for e in resumed.evidence if e.signal_id == "G1"]
    assert len(g1) == 1 and g1[0].scope == "country|Taiwan"
    assert {e.record_id for e in resumed.evidence if e.signal_id == "L1"} == l1_ids  # untouched
    g1_after = next(sig for a in resumed.scores[0].areas for sig in a.signals if sig.signal_id == "G1")
    assert g1_after.status == "known" and g1_after.score == 70
    assert resumed.stats["resumes"] == 1 and [c["scope"] for c in resumed.call_log][-1] == "country|Taiwan"
    assert "## Top 3 risks" in resumed.brief_markdown


def test_resume_drops_quotes_already_in_the_run(runs_dir):
    from supplier_risk.application.assessments import resume_assessment
    taipei = "Protests in Taipei disrupted the capital, officials said."
    g2 = {"signal_id": "G2", "level": "medium", "evidence_date": "2026-11-20", "date_basis": "published", "quote": taipei}
    first = factories(geo_records=[g2])
    first.geo_tariff = _failing_geo({"country|Taiwan"})
    # factories() above built the good agent; rebuild the failing one around the G2-recording script.
    good = factories(geo_records=[g2])

    def failing():
        agent = good.geo_tariff()
        original = agent.model.script
        agent.model.script = lambda req: (_ for _ in ()).throw(RuntimeError("429 (fake)")) \
            if "Signals for this run: G1." in _prompt(req) else original(req)
        return agent

    first.geo_tariff = failing
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="res2", factories=first, progress=lambda _: None))
    assert run.failed_scopes == ["country|Taiwan"] and [e.signal_id for e in run.evidence if e.quote == taipei] == ["G2"]
    # The retried G1 run comes back with the quote G2 already uses.
    resumed = asyncio.run(resume_assessment(run, load_rows(), factories=factories(geo_records=[G1_RECORD]),
                                            progress=lambda _: None))
    assert not [e for e in resumed.evidence if e.signal_id == "G1"]
    assert any(w.startswith("dropped G1 for country|Taiwan: quote already used by G2") for w in resumed.warnings)


def test_resume_legacy_run_uses_scopes_named_in_errors(runs_dir):
    from supplier_risk.application.assessments import resume_assessment
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="legacy", factories=factories(),
                                     progress=lambda _: None))
    legacy = run.model_copy(update={"failed_scopes": [], "errors": ["port|Keelung: _ResourceExhaustedError: 429"],
                                    "evidence": [e for e in run.evidence if e.signal_id != "L1"]})
    tracker = Tracker()
    resumed = asyncio.run(resume_assessment(legacy, load_rows(), factories=factories(tracker), progress=lambda _: None))
    assert tracker.calls.count("logistics") >= 1 and tracker.calls.count("geo") == 0
    assert [e.scope for e in resumed.evidence if e.signal_id == "L1"] == ["port|Keelung"]


def test_cli_resume(runs_dir, monkeypatch, capsys):
    import supplier_risk.application.assessments as wf
    first = factories()
    first.geo_tariff = _failing_geo({"country|Taiwan"})
    save_run(asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="cli", factories=first, progress=lambda _: None)))
    monkeypatch.setattr(wf, "AgentFactories", lambda: factories())
    cli_main(["--resume", "cli"])
    assert load_run("cli").failed_scopes == []
    assert "resume done: 1 recovered, 0 still failed" in capsys.readouterr().err


def test_call_log_records_calls_per_key_run(runs_dir, monkeypatch):
    # Count through ManagedGemini so model calls are attributed per key run.
    class CountingLlm(ScriptedLlm):
        async def generate_content_async(self, llm_request, stream=False):
            llm._count("calls")
            async for r in super().generate_content_async(llm_request, stream):
                yield r

    def make(script):
        return CountingLlm(script=script)

    f = AgentFactories(
        geo_tariff=lambda: build_geo_tariff_agent(make(evidence_script([G1_RECORD])), make(search_script)),
        logistics=lambda: build_logistics_agent(make(evidence_script([L1_RECORD])), make(search_script)),
        reporting=lambda: build_reporting_agent(make(report_script)),
    )
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="log", factories=f, progress=lambda _: None))
    log = {c["scope"]: c for c in run.call_log}
    assert len(log) == 5 and all(c["status"] == "ok" for c in log.values())
    g1 = log["country|Taiwan"]
    assert g1["searches"] == 1 and g1["records"] == 1
    assert g1["model_calls"] == 4  # geo: search call, record call, final answer; plus 1 nested search model call


def test_search_agent_is_capped_at_two_calls_per_signal(runs_dir):
    """An agent that keeps searching gets refused after 2 searches per signal."""
    attempts = []

    def greedy(req):
        last = _last_response(req)
        if last is not None and last.name == "search_agent" and "search limit reached" in json.dumps(last.response):
            return _text("Stopping.")
        attempts.append(1)
        return _call("search_agent", request=f"query {len(attempts)}")

    tracker = Tracker()
    f = factories(tracker)
    f.geo_tariff = lambda: build_geo_tariff_agent(ScriptedLlm(script=greedy),
                                                  ScriptedLlm(script=search_script, tracker=tracker, label="search"))
    run = asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id="cap", factories=f, progress=lambda _: None))
    g1 = next(c for c in run.call_log if c["scope"] == "country|Taiwan")
    assert g1["searches"] == 2  # G1 only: 2 per signal
    t = next(c for c in run.call_log if c["scope"] == "tariff|851762|Taiwan|India")
    assert t["searches"] == 4  # T1 + T2
    # Geo runs hit their caps (G1: 2, G2: 2, T1+T2: 4); the two logistics fakes search once each.
    assert tracker.calls.count("search") == 2 + 2 + 4 + 1 + 1


def test_standing_rule_dates_must_be_publish_dates():
    for sid, extra in (("G2", {"level": "medium"}), ("T1", {"value": 20.0, "value_basis": "exact", "level": None})):
        base = {**GOOD, "signal_id": sid, "quote": "Strategic trade rules were updated with 20% duty listed",
                **extra}
        state = {**STATE, "scope": None}
        rec, err = check(state=state, base=base, date_basis="event")
        assert rec is None and "standing rule" in err and "effective_date" in err
        rec, err = check(state=state, base=base, date_basis="published", effective_date="2011-01-01")
        assert err is None and rec["date_basis"] == "published" and rec["effective_date"] == "2011-01-01"
        rec, err = check(state=state, base=base, evidence_date=None)
        assert err is None and rec["evidence_date"] is None  # no publish date -> null -> stale
    assert check(signal_id="G1", date_basis="event")[1] is None  # events are fine for G1


def test_new_tier_2_domains():
    from supplier_risk.domain.sources import source_tier
    t = config.tier_table()
    for d in ("asia.nikkei.com", "economictimes.indiatimes.com", "lloydslist.com", "www.joc.com", "splash247.com",
              "www.freightos.com", "xeneta.com", "www.drewry.co.uk", "theloadstar.com", "container-news.com"):
        assert source_tier(d, t) == 2, d
    assert source_tier("kuehne-nagel.com", t) == 3


def test_search_agent_prefers_official_sources():
    from supplier_risk.adapters.agents.adk.search_agent import INSTRUCTION
    assert "Prefer official sources" in INSTRUCTION and "port" in INSTRUCTION and "customs" in INSTRUCTION


def test_high_severity_phrase_with_lower_level_warns_but_records():
    rec, err = check(signal_id="L1", agent="logistics_agent", level="medium",
                     quote="BNCT at Busan port remains severely congested with yard density around 95%")
    assert err is None and rec["level"] == "medium"
    assert "severely congested" in rec["level_warning"]
    rec, err = check(signal_id="L1", agent="logistics_agent", level="high",
                     quote="BNCT at Busan port remains severely congested with yard density around 95%")
    assert err is None and rec["level_warning"] is None
    assert check(level="medium", quote="Protests rose in Taipei")[0]["level_warning"] is None


def test_anchor_phrases_in_signals_and_instructions():
    from supplier_risk.domain.signals import LEVEL_ANCHORS
    from supplier_risk.adapters.agents.adk.logistics_agent import INSTRUCTION
    assert {"severely congested", "suspended", "closed"} <= set(LEVEL_ANCHORS["high"])
    assert {"moderate", "rising"} <= set(LEVEL_ANCHORS["medium"])
    assert {"normal", "no delays", "unchanged"} <= set(LEVEL_ANCHORS["low"])
    assert "'severely congested'" in INSTRUCTION and "-> high or severe" in INSTRUCTION


def test_ranking_table_shows_domain_not_redirect_url(runs_dir):
    from supplier_risk.domain.brief import ranking_table
    run = asyncio.run(run_assessment(rows("SUP-006"), AS_OF, run_id="url", factories=factories(),
                                     progress=lambda _: None))
    table = ranking_table(run.scores)
    assert "vertexaisearch" not in table
    assert "vertexaisearch" not in run.brief_markdown.split("## Ranking")[1]


def test_reporting_instruction_mitigation_rules():
    from supplier_risk.adapters.agents.adk.reporting_agent import INSTRUCTION
    assert "top driver's actual metric" in INSTRUCTION and "float shortfall" in INSTRUCTION
    assert "physically possible" in INSTRUCTION


# --- P2.7: revalidate saved evidence ---------------------------------------------------------------------

T1_OK = {"signal_id": "T1", "value": 5.0, "value_basis": "exact", "evidence_date": "2026-11-20",
         "date_basis": "published", "quote": "Current customs duty on HS 851762 is 5% for imports into India."}
L1_SEVERE = {"signal_id": "L1", "level": "medium", "evidence_date": "2026-11-25", "date_basis": "event",
             "quote": "Keelung port remains severely congested with yard density near 95%."}


def _sample_run(run_id="rv", geo=None, logi=None):
    return asyncio.run(run_assessment(rows("SUP-002"), AS_OF, run_id=run_id,
                                      factories=factories(geo_records=geo or [G1_RECORD, T1_OK],
                                                          logi_records=logi or [L1_RECORD]),
                                      progress=lambda _: None))


def _legacy(run, signal_id, **changes):
    """Simulate a record saved before a rule existed."""
    return run.model_copy(update={"evidence": [e.model_copy(update=changes) if e.signal_id == signal_id else e
                                               for e in run.evidence]})


def _sig(run, sid):
    return next(x for a in run.scores[0].areas for x in a.signals if x.signal_id == sid)


def test_revalidate_valid_run_changes_nothing(runs_dir):
    from supplier_risk.application.assessments import revalidate
    run = _sample_run()
    again, report = revalidate(run, load_rows())
    assert report.rejected == [] and report.new_warnings == [] and report.restored == []
    assert [s.model_dump() for s in again.scores] == [s.model_dump() for s in run.scores]
    assert all(e.status == "ok" for e in again.evidence)


def test_revalidate_rejects_event_dated_t1_and_scores_it_as_missing(runs_dir):
    from supplier_risk.application.assessments import rerender, revalidate
    run = _sample_run()
    assert _sig(run, "T1").status == "known"
    legacy = _legacy(run, "T1", date_basis="event")  # allowed before P2.6
    fixed, report = revalidate(legacy, load_rows())
    assert [(e.signal_id, "standing rule" in r) for e, r in report.rejected] == [("T1", True)]
    t1 = [e for e in fixed.evidence if e.signal_id == "T1"]
    assert all(e.status == "rejected" and "standing rule" in e.rejection_reason for e in t1)
    sig = _sig(fixed, "T1")
    assert sig.status == "missing" and sig.reason.startswith("rejected: ")
    assert any(w.startswith("rejected T1 for tariff|851762|Taiwan|India") for w in fixed.warnings)
    brief = rerender(fixed).brief_markdown
    assert "T1 rejected" in brief  # data gaps say why the signal is gone


def test_revalidate_attaches_new_warning_without_rejecting(runs_dir):
    from supplier_risk.application.assessments import revalidate
    run = _sample_run(logi=[L1_SEVERE])
    assert next(e for e in run.evidence if e.signal_id == "L1").level_warning  # checked at record time now
    legacy = _legacy(run, "L1", level_warning=None)  # recorded before the check existed
    fixed, report = revalidate(legacy, load_rows())
    assert report.rejected == []
    assert [(e.signal_id, "severely congested" in w) for e, w in report.new_warnings] == [("L1", True)]
    assert _sig(fixed, "L1").status == "known"  # a warning never removes evidence


def test_revalidate_restores_a_record_that_now_passes(runs_dir):
    from supplier_risk.application.assessments import revalidate
    run = _legacy(_sample_run(), "G1", status="rejected", rejection_reason="old rule")
    assert _sig(revalidate(run, load_rows())[0], "G1").status == "known"
    assert [e.signal_id for e in revalidate(run, load_rows())[1].restored] == ["G1"]


def test_revalidate_rejects_a_reused_quote(runs_dir):
    from datetime import datetime, timezone
    from supplier_risk.application.assessments import revalidate
    run = _sample_run()
    g1 = next(e for e in run.evidence if e.signal_id == "G1")
    copy = g1.model_copy(update={"signal_id": "G2", "record_id": "dup", "scope": "country_item|Taiwan|optical transceivers",
                                 "level": "medium", "retrieved_at": datetime(2030, 1, 1, tzinfo=timezone.utc)})
    fixed, report = revalidate(run.model_copy(update={"evidence": [*run.evidence, copy]}), load_rows())
    assert [(e.signal_id, r) for e, r in report.rejected] == [("G2", "quote already used by G1 for country|Taiwan")]
    assert _sig(fixed, "G1").status == "known"


def test_revalidate_rejects_unverified_source(runs_dir):
    from supplier_risk.application.assessments import revalidate
    legacy = _legacy(_sample_run(), "G1", source="https://example.org/typed-by-model")
    _, report = revalidate(legacy, load_rows())
    assert [e.signal_id for e, _ in report.rejected] == ["G1"]
    assert "copied from one search result line" in report.rejected[0][1]


def test_pick_prefers_valid_over_rejected_evidence():
    from supplier_risk.domain.models import Evidence
    from supplier_risk.domain.scoring import score_supplier
    base = dict(supplier_id="SUP-X", signal_id="G1", quote="q", source="https://x.example", source_tier=2,
                retrieved_at="2026-11-29T00:00:00Z")
    old_ok = Evidence(**base, level="high", evidence_date=date(2026, 11, 20))
    new_bad = Evidence(**base, level="low", evidence_date=date(2026, 11, 28), status="rejected", rejection_reason="x")
    s = score_supplier(SupplierRef(supplier_id="SUP-X", supplier_name="x"), [old_ok, new_bad], AS_OF)
    g1 = next(x for a in s.areas for x in a.signals if x.signal_id == "G1")
    assert g1.status == "known" and g1.score == 70
    s2 = score_supplier(SupplierRef(supplier_id="SUP-X", supplier_name="x"), [new_bad], AS_OF)
    g1 = next(x for a in s2.areas for x in a.signals if x.signal_id == "G1")
    assert g1.status == "missing" and g1.reason == "rejected: x"


def test_resume_revalidates_existing_records(runs_dir):
    from supplier_risk.application.assessments import resume_assessment
    run = _legacy(_sample_run(), "T1", date_basis="event")
    resumed = asyncio.run(resume_assessment(run, load_rows(), factories=factories(), progress=lambda _: None))
    assert all(e.status == "rejected" for e in resumed.evidence if e.signal_id == "T1")
    assert _sig(resumed, "T1").reason.startswith("rejected: ")


def test_cli_revalidate(runs_dir, capsys):
    save_run(_legacy(_sample_run(run_id="clirv"), "T1", date_basis="event"))
    cli_main(["--revalidate", "clirv"])  # the autouse fixture fails the test if Gemini is called
    out = capsys.readouterr().out
    assert "1 newly rejected" in out and "| T1 | tariff|851762|Taiwan|India |" in out
    assert "Before:" in out and "After:" in out
    assert load_run("clirv").warnings[0].startswith("rejected T1")

