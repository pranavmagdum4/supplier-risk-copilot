"""Evidence rules through the policy engine, on typed contexts (no ADK state). No model calls."""

from datetime import date
from typing import Any

import pytest

from supplier_risk.domain.keys import build_jobs
from supplier_risk.domain.models import Evidence, GroundingSource
from supplier_risk.domain.policy.context import EvidenceArgs, PolicyContext
from supplier_risk.domain.policy.engine import evaluate
from supplier_risk.domain.scoring import score_signal
from supplier_risk.domain.signals import SIGNALS
from tests.support.fakes import AS_OF, REDIRECT, REF, SRC, orders

# A context "spec": plain data that check() turns into a PolicyContext.
SNIPPET = "Published November 20, 2026: protests disrupted the capital, officials said."
STATE: dict[str, Any] = {
    "as_of": "2026-11-29",
    "scope": "country|Taiwan",
    "sources": {
        SRC: {"source_id": SRC, "uri": REDIRECT, "title": "reuters.com", "domain": "reuters.com", "snippets": [SNIPPET]}
    },
}
GOOD = dict(
    signal_id="G1",
    source=SRC,
    evidence_date="2026-11-20",
    date_basis="published",
    quote="protests disrupted the capital",
    level="high",
    rationale="Protests in Taiwan's capital show political tension in the origin country.",
)
T1_STATE = {**STATE, "scope": "tariff|851762|Taiwan|India"}
INDIA_QUOTE = (
    "some specific items may attract a 0% BCD, other general apparatus under 8517.62.90 "
    "may attract a 20% BCD, with IGST at 18%"
)
T1_GOOD = dict(
    signal_id="T1",
    source=SRC,
    evidence_date="2026-11-20",
    date_basis="published",
    quote=INDIA_QUOTE,
    value=20.0,
    value_basis="range_max",
    rationale="India's duty on HS 851762 from Taiwan ranges up to 20% BCD across sub-codes.",
)
TW_STATE = {**STATE, "key_terms": ["Taiwan", "Taiwanese", "Taipei", "ROC"]}


def with_source(state: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {**state, "sources": {SRC: {**state["sources"][SRC], **changes}}}


def context(agent: str, spec: dict[str, Any]) -> PolicyContext:
    return PolicyContext(
        tiers=REF.tiers,
        agent_name=agent,
        as_of=date.fromisoformat(spec["as_of"]) if spec.get("as_of") else None,
        scope=spec.get("scope"),
        run_signals=tuple(spec.get("signals") or ()),
        key_terms=tuple(spec.get("key_terms") or ()),
        grounding={k: GroundingSource(**v) for k, v in spec.get("sources", {}).items()},
        session_quotes=tuple(spec.get("session_quotes", ())),
    )


def verdict(agent="geo_tariff_agent", state=None, base=None, raw=False, **over):
    """Evaluate GOOD (or base) with overrides. Unless raw=True, the quote gets its own search line
    dated November 20, 2026, as real search output would carry it."""
    args = {**(base or GOOD), **over}
    state = dict(state or STATE)
    if not raw and SRC in state.get("sources", {}) and args.get("quote"):
        line = f"[published 2026-11-20] Published November 20, 2026: {args['quote']}"
        state = with_source(state, snippets=[*state["sources"][SRC].get("snippets", []), line])
    return evaluate(EvidenceArgs.from_mapping(args), context(agent, state))


def check(**kw):
    v = verdict(**kw)
    return v.record, v.reason


def test_valid_record_resolves_grounding_source():
    rec, err = check()
    assert err is None
    assert rec["source"] == REDIRECT and rec["source_verified"] and rec["source_domain"] == "reuters.com"
    assert rec["date_basis"] == "published" and rec["rationale"].startswith("Protests in Taiwan")
    assert check(source=f"[{SRC}]")[1] is None


@pytest.mark.parametrize(
    "over, msg, rule_id",
    [
        ({"source": ""}, "source is required", "SOURCE_RESOLVES"),
        ({"source": "src-000000"}, "unknown source id", "SOURCE_RESOLVES"),
        ({"source": "reuters"}, "source must be", "SOURCE_RESOLVES"),
        ({"evidence_date": "Nov 20 2026"}, "YYYY-MM-DD or null", "EVIDENCE_DATE_FORMAT"),
        (
            {"evidence_date": "2026-12-01", "quote": "On December 1, 2026 protests began"},
            "after the assessment date",
            "DATE_NOT_AFTER_AS_OF",
        ),
        ({"quote": ""}, "quote is required", "QUOTE_REQUIRED"),
        ({"quote": " ".join(["word"] * 26)}, "max is 25", "QUOTE_MAX_WORDS"),
        ({"level": "moderate"}, "needs level in", "CATEGORICAL_NEEDS_LEVEL"),
        ({"level": None}, "needs level in", "CATEGORICAL_NEEDS_LEVEL"),
        ({"value": 3.0}, "pass level, not value", "CATEGORICAL_NEEDS_LEVEL"),
        ({"value_basis": "exact"}, "pass level, not value", "CATEGORICAL_NEEDS_LEVEL"),
        ({"signal_id": "S1"}, "comes from the CSV", "SIGNAL_FROM_SEARCH"),
        ({"signal_id": "L1"}, "may only record", "SIGNAL_ALLOWED_FOR_AGENT"),
        ({"signal_id": "Z9"}, "unknown signal_id", "SIGNAL_KNOWN"),
        (
            {"level": "low", "quote": "No news found about unrest"},
            "'no news found' is not evidence",
            "QUOTE_NOT_NO_NEWS",
        ),
        (
            {"level": "low", "quote": "We could not find any reports"},
            "'no news found' is not evidence",
            "QUOTE_NOT_NO_NEWS",
        ),
        (
            {"level": "low", "source": "https://example.org/x", "quote": "On November 20, 2026 Taipei was calm"},
            "copied from one search result line",
            "QUOTE_ANCHORED_TO_LINE",
        ),  # a typed URL has no grounded line
        ({"level": "low", "evidence_date": None}, "level 'low' needs a dated source", "LOW_NEEDS_DATE"),
        ({"rationale": ""}, "rationale is required", "RATIONALE_REQUIRED"),
        ({"rationale": "Elections happened somewhere and tension rose."}, "name it (Taiwan)", "RATIONALE_NAMES_KEY"),
        ({"rationale": " ".join(["Taiwan"] * 41)}, "at most 40 words", "RATIONALE_MAX_WORDS"),
        ({"date_basis": None}, "date_basis must be one of", "DATE_BASIS_VALID"),
        ({"date_basis": "guessed"}, "date_basis must be one of", "DATE_BASIS_VALID"),
    ],
)
def test_record_evidence_rejects(over, msg, rule_id):
    v = verdict(**over)
    assert v.record is None and msg in v.reason
    assert v.rejection.rule_id == rule_id


def test_dated_low_with_grounded_source_is_allowed():
    rec, err = check(level="low", quote="Port authority reports normal operations this week")
    assert err is None and rec["level"] == "low"


# Dates must come from the source text.


def test_date_not_in_text_is_rejected():
    v = verdict(evidence_date="2026-11-29")  # e.g. the model filled in today
    assert v.record is None and v.rejection.rule_id == "DATE_IN_SOURCE_TEXT"
    assert "2026-11-29 is not written in the quote or its search line" in v.reason
    assert "dates found there: 2026-11-20" in v.reason


def test_date_in_quote_is_accepted():
    state = with_source(STATE, snippets=["[undated] On 28 Nov 2026 Taiwan saw large protests"])
    rec, err = check(
        state=state,
        raw=True,
        quote="On 28 Nov 2026 Taiwan saw large protests",
        evidence_date="2026-11-28",
        date_basis="event",
    )
    assert err is None and rec["date_basis"] == "event"


def test_date_must_be_in_the_quotes_own_line():
    state = with_source(
        STATE,
        snippets=["[published 2026-11-20] Markets in Taipei were calm.", "[undated] Protests disrupted the capital."],
    )
    rec, err = check(state=state, raw=True, quote="Protests disrupted the capital")
    assert rec is None and "not written in the quote or its search line" in err


def test_null_date_is_recorded_and_stale():
    rec, err = check(evidence_date=None, date_basis="published")
    assert err is None and rec["evidence_date"] is None and rec["date_basis"] is None
    ev = Evidence(
        supplier_id="SUP-002",
        retrieved_at="2026-11-29T00:00:00Z",
        **{k: rec[k] for k in ("signal_id", "level", "quote", "source", "evidence_date", "rationale")},
    )
    s = score_signal(SIGNALS["G1"], ev, AS_OF)
    assert s.status == "stale" and s.score is None and s.reason == "no publish date"


# T1 must be quoted, not calculated.


def test_t1_value_not_in_quote_is_rejected():
    v = verdict(state=T1_STATE, base=T1_GOOD, value=43.96, value_basis="exact")  # a computed landed rate
    assert v.record is None and "does not appear in the quote" in v.reason and "never calculate" in v.reason
    assert v.rejection.rule_id == "T1_VALUE_IN_QUOTE"


def test_t1_vat_gst_igst_rate_is_rejected():
    v = verdict(state=T1_STATE, base=T1_GOOD, value=18.0, value_basis="exact")
    assert v.record is None and "VAT/GST/IGST" in v.reason and v.rejection.rule_id == "T1_NOT_A_TAX_RATE"


def test_t1_range_is_recorded_as_range_max():
    rec, err = check(state=T1_STATE, base=T1_GOOD)
    assert err is None and rec["value"] == 20.0 and rec["value_basis"] == "range_max"


def test_t1_range_max_must_be_the_highest_duty_rate():
    v = verdict(state=T1_STATE, base=T1_GOOD, value=0.0)
    assert v.record is None and "highest duty rate (20.0%)" in v.reason
    assert v.rejection.rule_id == "T1_RANGE_MAX_IS_HIGHEST"


def test_t1_exact_rate_and_basis_rules():
    exact = dict(quote="Basic customs duty on HS 851762 from Taiwan is 7.5%", value=7.5, value_basis="exact")
    assert check(state=T1_STATE, base=T1_GOOD, **exact)[1] is None
    assert (
        "range_max needs the quote to show a range"
        in check(state=T1_STATE, base=T1_GOOD, **{**exact, "value_basis": "range_max"})[1]
    )
    assert verdict(state=T1_STATE, base=T1_GOOD, value_basis=None).rejection.rule_id == "T1_VALUE_BASIS_SET"
    assert "needs value_basis" in check(state=T1_STATE, base=T1_GOOD, value_basis=None)[1]
    assert "pass value" in check(state=T1_STATE, base=T1_GOOD, value=None, level="high")[1]
    assert "needs value" in check(state=T1_STATE, base=T1_GOOD, value=-1.0)[1]
    free = dict(quote="Servers under HS 851762 enter India duty-free under the ITA", value=0.0, value_basis="exact")
    assert check(state=T1_STATE, base=T1_GOOD, **free)[1] is None


# Rationale.


def test_rationale_names_lane_or_hs_code():
    lane = {**STATE, "scope": "lane|Taiwan → India"}
    ok = dict(signal_id="G3", level="medium", rationale="Naval drills near the route from Taiwan raise risk.")
    assert check(agent="logistics_agent", state=lane, **ok)[1] is None
    assert (
        "name it (Taiwan, India)"
        in check(agent="logistics_agent", state=lane, **{**ok, "rationale": "Shipping is generally slower."})[1]
    )
    hs = check(state=T1_STATE, base=T1_GOOD, rationale="HS 8517.62 duty runs up to 20% across sub-codes.")
    assert hs[1] is None


# Effective dates.


def test_effective_date_recorded_separately_from_publish_date():
    rec, err = check(
        signal_id="T2", quote="Duties on servers rise to 15% effective January 1, 2027", effective_date="2027-01-01"
    )
    assert err is None
    assert rec["evidence_date"] == "2026-11-20" and rec["effective_date"] == "2027-01-01"  # future is fine
    rec, err = check()
    assert err is None and rec["effective_date"] is None  # optional when the source states none


@pytest.mark.parametrize(
    "quote",
    [
        "Duties on servers rise to 15% effective January 1, 2027",
        "The new rate takes effect on 2027-01-01 for HS 851762",
        "Tariff increase applies from 1 March next year",
    ],
)
def test_t2_needs_effective_date_when_quote_states_one(quote):
    v = verdict(signal_id="T2", quote=quote)
    assert v.record is None and "pass it as effective_date" in v.reason
    assert v.rejection.rule_id == "T2_EFFECTIVE_DATE_STATED"


def test_t2_without_stated_date_needs_no_effective_date():
    assert check(signal_id="T2", quote="Officials are reviewing tariffs on Taiwanese electronics")[1] is None


def test_bad_effective_date_rejected():
    assert "effective_date must be YYYY-MM-DD or null" in check(effective_date="next January")[1]


# Which agent and run may record what.


def test_agents_limited_to_their_signals():
    lane = {**STATE, "scope": "lane|Taiwan → India"}
    assert check(agent="logistics_agent", state=lane, signal_id="L2")[1] is None
    assert check(agent="logistics_agent", state=lane, signal_id="G3")[1] is None
    assert "may only record" in check(agent="logistics_agent", signal_id="G1")[1]
    assert "may only record" in check(agent="geo_tariff_agent", signal_id="G3")[1]


def test_run_signals_restrict_what_a_run_records():
    state = {**STATE, "signals": ["G1"]}
    assert check(state=state)[1] is None
    v = verdict(state=state, signal_id="G2")
    assert "this run covers only ['G1']" in v.reason and v.rejection.rule_id == "SIGNAL_IN_RUN"


# One quote per signal, key named, explicit low, source tiers.


def test_quote_already_recorded_for_another_signal_is_rejected():
    state = {**STATE, "session_quotes": [("L2", "Protests disrupted the CAPITAL!")]}
    v = verdict(state=state)  # same words as GOOD's quote, different case and punctuation
    assert v.record is None and "already recorded for L2" in v.reason and "only one signal" in v.reason
    assert v.rejection.rule_id == "QUOTE_NOT_REUSED_IN_SESSION"


def test_key_must_be_named_in_the_quotes_own_line():
    lines = [
        "[published 2026-11-20] Protests disrupted the capital, officials said.",
        "[published 2026-11-20] Taiwan's central bank held rates.",
    ]
    state = with_source(TW_STATE, snippets=lines)
    v = verdict(state=state, raw=True, quote="Protests disrupted the capital")
    assert v.record is None and "own search line doesn't name the key" in v.reason  # Taiwan is only in another line
    assert v.rejection.rule_id == "KEY_NAMED_IN_LINE"
    named = with_source(state, snippets=["[published 2026-11-20] Protests in Taipei disrupted the capital."])
    assert check(state=named, raw=True, quote="Protests in Taipei disrupted the capital")[1] is None  # alias


def test_quote_must_come_from_a_search_line():
    rec, err = check(raw=True, quote="Unrest spread across Taiwan overnight")
    assert rec is None and "copied from one search result line" in err


def test_ellipsis_fragments_must_share_one_line():
    lines = [
        "[published 2026-11-20] Protests in Taipei disrupted the capital, officials said on Friday.",
        "[published 2026-11-20] Police closed roads near the port.",
    ]
    state = with_source(TW_STATE, snippets=lines)
    assert check(state=state, raw=True, quote="Protests in Taipei ... officials said")[1] is None
    rec, err = check(state=state, raw=True, quote="Protests in Taipei ... closed roads near the port")
    assert rec is None and "copied from one search result line" in err


def test_src_markers_are_stripped_from_quotes():
    state = with_source(TW_STATE, snippets=["[published 2026-11-20] Protests in Taipei disrupted the capital."])
    rec, err = check(state=state, raw=True, quote=f"Protests in Taipei disrupted the capital. [{SRC}]")
    assert err is None and rec["quote"] == "Protests in Taipei disrupted the capital."


def _lane_job():
    return next(j for j in build_jobs(orders("SUP-002"), AS_OF, REF) if j.scope == "lane|Taiwan → India")


# The two quotes that slipped through on 2026-11-30, with their real search lines.
INTRO = (
    "As of November 2026, the maritime route between Taiwan and India continues to operate despite "
    "significant global shipping disruptions caused by conflicts in the Middle East and pressures on major chokepoints."
)
G3_LINE = (
    "* [published 2026-11-26] UNCTAD reports that global maritime trade faces zero growth in 2026 due to "
    "simultaneous pressures on four critical chokepoints: the Strait of Hormuz, the Red Sea and Suez Canal, "
    "the Black Sea, and the Panama Canal."
)
L2_LINE = (
    "* [published 2026-11-28] Disruptions to these strategic chokepoints have forced vessels onto longer, "
    "costlier voyages, resulting in increased transit times, higher fuel costs, and freight rate volatility."
)
G3_QUOTE = (
    "global maritime trade faces zero growth in 2026 due to pressures on critical chokepoints: "
    "the Strait of Hormuz, the Red Sea and Suez Canal."
)
L2_QUOTE = (
    "Disruptions to these strategic chokepoints have forced vessels onto longer, costlier voyages, "
    "resulting in increased transit times, higher fuel costs, and freight rate volatility."
)
G3_VERBATIM = (
    "maritime trade faces zero growth in 2026 due to simultaneous pressures on four "
    "critical chokepoints: the Strait of Hormuz, the Red Sea and Suez Canal"
)  # 24 words


def _lane_state(lines: list[str], domain: str) -> dict[str, Any]:
    lane = _lane_job()
    spec = {**STATE, "scope": lane.scope, "key_terms": lane.terms, "signals": ["G3", "L2"]}
    return with_source(spec, domain=domain, snippets=lines)


@pytest.mark.parametrize(
    "sid, level, quote, line, date_, domain, reason",
    [
        # As recorded: the G3 quote isn't even verbatim ("simultaneous", "four" dropped).
        ("G3", "high", G3_QUOTE, G3_LINE, "2026-11-26", "un.org", "copied from one search result line"),
        # Copied word for word, it still names no place on the Taiwan → India route.
        ("G3", "high", G3_VERBATIM, G3_LINE, "2026-11-26", "un.org", "doesn't name a place on this lane's route"),
        ("L2", "medium", L2_QUOTE, L2_LINE, "2026-11-28", "unctad.org", "doesn't name a place on this lane's route"),
    ],
)
def test_todays_failing_g3_and_l2_quotes_are_rejected(sid, level, quote, line, date_, domain, reason):
    rec, err = check(
        agent="logistics_agent",
        state=_lane_state([INTRO, line], domain),
        raw=True,
        signal_id=sid,
        level=level,
        quote=quote,
        evidence_date=date_,
        rationale="The Taiwan to India route is exposed to chokepoint pressure.",
    )
    assert rec is None and reason in err  # INTRO names Taiwan, but it isn't the quote's own line


def test_on_route_lane_quote_is_accepted():
    line = "* [published 2026-11-26] Naval drills in the Strait of Malacca slowed container traffic this week."
    rec, err = check(
        agent="logistics_agent",
        state=_lane_state([INTRO, line], "reuters.com"),
        raw=True,
        signal_id="G3",
        level="medium",
        quote="Naval drills in the Strait of Malacca slowed container traffic",
        evidence_date="2026-11-26",
        rationale="Drills on the Malacca leg affect Taiwan to India sailings.",
    )
    assert err is None and rec["source_tier"] == 2


def test_quote_must_not_contain_date_labels():
    rec, err = check(quote="[event 2026-11-20] protests disrupted the capital")
    assert rec is None and "only source text" in err
    rec, err = check(quote="As of November 20, 2026 (date of the event), protests disrupted the capital")
    assert rec is None and "only source text" in err


@pytest.mark.parametrize(
    "sid, quote, ok",
    [
        ("T2", "Officials said the duty on HS 851762 will remain unchanged through 2027", True),
        ("T2", "India has no plans to revise duties on telecom equipment", True),
        ("T2", "Basic Customs Duty (0% to 20%)", False),  # current facts only
        ("L1", "Keelung port is operating normally with no delays", True),
        ("L1", "Keelung handled 1.2 million TEU this year", False),
        ("G1", "Taiwan remains stable after orderly elections", True),
    ],
)
def test_low_needs_normal_conditions_wording(sid, quote, ok):
    agent = "logistics_agent" if sid == "L1" else "geo_tariff_agent"
    v = verdict(agent=agent, signal_id=sid, level="low", quote=quote)
    assert (v.reason is None) == ok, v.reason
    if not ok:
        assert "needs" in v.reason and "not just a list of current facts" in v.reason
        assert v.rejection.rule_id == "LOW_NEEDS_NORMAL_WORDING"


def test_low_needs_tier_1_or_2_but_tier_3_can_support_higher_levels():
    calm = "Taipei remains calm and stable"
    v = verdict(state=with_source(STATE, domain="mindcast-ai.com"), level="low", quote=calm)
    assert v.record is None and "tier 1 (official) or tier 2" in v.reason and "tier 3" in v.reason
    assert v.rejection.rule_id == "LOW_NEEDS_TIER_1_2"
    rec, err = check(state=with_source(STATE, domain="mindcast-ai.com"), level="medium", quote=calm)
    assert err is None and rec["source_tier"] == 3
    rec, err = check(state=with_source(STATE, domain="reuters.com"), level="low", quote=calm)
    assert err is None and rec["source_tier"] == 2


def test_standing_rule_dates_must_be_publish_dates():
    for sid, extra in (("G2", {"level": "medium"}), ("T1", {"value": 20.0, "value_basis": "exact", "level": None})):
        base = {**GOOD, "signal_id": sid, "quote": "Strategic trade rules were updated with 20% duty listed", **extra}
        state = {**STATE, "scope": None}
        v = verdict(state=state, base=base, date_basis="event")
        assert v.record is None and "standing rule" in v.reason and "effective_date" in v.reason
        assert v.rejection.rule_id == "STANDING_RULE_PUBLISH_DATE"
        rec, err = check(state=state, base=base, date_basis="published", effective_date="2011-01-01")
        assert err is None and rec["date_basis"] == "published" and rec["effective_date"] == "2011-01-01"
        rec, err = check(state=state, base=base, evidence_date=None)
        assert err is None and rec["evidence_date"] is None  # no publish date -> null -> stale
    assert check(signal_id="G1", date_basis="event")[1] is None  # events are fine for G1


def test_high_severity_phrase_with_lower_level_warns_but_records():
    v = verdict(
        signal_id="L1",
        agent="logistics_agent",
        level="medium",
        quote="BNCT at Busan port remains severely congested with yard density around 95%",
    )
    assert v.reason is None and v.record["level"] == "medium"
    assert "severely congested" in v.record["level_warning"]
    assert [w.rule_id for w in v.warnings] == ["LEVEL_SEVERITY_PHRASE"]
    rec, err = check(
        signal_id="L1",
        agent="logistics_agent",
        level="high",
        quote="BNCT at Busan port remains severely congested with yard density around 95%",
    )
    assert err is None and rec["level_warning"] is None
    assert check(level="medium", quote="Protests rose in Taipei")[0]["level_warning"] is None
