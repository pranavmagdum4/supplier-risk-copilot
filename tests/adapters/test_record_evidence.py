"""record_evidence: ADK session state -> typed PolicyContext -> the domain policy engine."""

from datetime import date

from supplier_risk.adapters.agents.adk.grounding import GROUNDING_PREFIX
from supplier_risk.adapters.agents.adk.record_evidence import context_from_state, validate_evidence
from tests.support.fakes import REDIRECT, REF, SRC

SOURCE = {"source_id": SRC, "uri": REDIRECT, "title": "reuters.com", "domain": "reuters.com",
          "snippets": ["[published 2026-11-20] Protests in Taipei disrupted the capital."]}  # fmt: skip
STATE = {"as_of": "2026-11-29", "scope": "country|Taiwan", "signals": ["G1"], "key_terms": ["Taiwan", "Taipei"],
         GROUNDING_PREFIX + SRC: SOURCE, "search_calls": 1}  # fmt: skip
ARGS = dict(signal_id="G1", source=SRC, evidence_date="2026-11-20", date_basis="published",
            quote="Protests in Taipei disrupted the capital", level="high",
            rationale="Protests in Taiwan's capital show political tension.")  # fmt: skip


def test_context_from_state_maps_every_field():
    state = {**STATE, "evidence:abc": {"signal_id": "L2", "quote": "q"}}
    ctx = context_from_state("geo_tariff_agent", state, REF.tiers)
    assert ctx.agent_name == "geo_tariff_agent" and ctx.as_of == date(2026, 11, 29) and ctx.scope == "country|Taiwan"
    assert ctx.run_signals == ("G1",) and ctx.key_terms == ("Taiwan", "Taipei")
    assert list(ctx.grounding) == [SRC] and ctx.grounding[SRC].uri == REDIRECT
    assert ctx.session_quotes == (("L2", "q"),) and ctx.tiers == REF.tiers


def test_empty_state_means_no_restrictions():
    ctx = context_from_state("", {}, REF.tiers)
    assert ctx.as_of is None and ctx.run_signals == () and ctx.key_terms == () and ctx.grounding == {}


def test_validate_from_state_accepts_and_rejects_like_the_engine():
    rec, err = validate_evidence("geo_tariff_agent", STATE, ARGS)
    assert err is None and rec["source"] == REDIRECT and rec["source_tier"] == 2 and rec["scope"] == "country|Taiwan"
    state = {**STATE, "evidence:abc": {"signal_id": "L2", "quote": ARGS["quote"]}}
    rec, err = validate_evidence("geo_tariff_agent", state, ARGS)
    assert rec is None and "already recorded for L2" in err
