"""record_evidence: the evidence agents' only side-effecting tool. A thin wrapper over the policy engine.

It builds a typed PolicyContext from the ADK session state, asks the domain policy engine
(supplier_risk.domain.policy) to judge the arguments, and stores accepted records in state.

record_evidence returns {"status": "error", ...} instead of raising, so the agent can read the
problem and retry. Each record goes under its own state key so parallel tool calls can't
overwrite each other.
"""

import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

from google.adk.tools import ToolContext

from supplier_risk.adapters.agents.adk.grounding import GROUNDING_PREFIX
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.domain.models import GroundingSource
from supplier_risk.domain.policy.context import EvidenceArgs, PolicyContext
from supplier_risk.domain.policy.engine import evaluate
from supplier_risk.domain.signals import SIGNALS
from supplier_risk.domain.sources import TierTable

# Session state keys. The workflow sets as_of, scope, signals and key_terms before the agent runs.
STATE_SEARCH_CALLS = "search_calls"  # search_agent calls made in this evidence-agent run
EVIDENCE_PREFIX = "evidence:"
STATE_KEY_TERMS = "key_terms"  # names that count as naming this key
STATE_AS_OF = "as_of"
STATE_SCOPE = "scope"
STATE_SIGNALS = "signals"  # the signals this run may record


def _error(msg: str) -> dict[str, Any]:
    return {
        "status": "error",
        "error": msg,
        "hint": "Fix the problem and call record_evidence "
        "again, or leave the signal missing if no dated, key-specific source supports it.",
    }


def _as_of(state: Mapping[str, Any]) -> date | None:
    """The run's assessment date, if the workflow set one. Never defaults to today."""
    raw = state.get(STATE_AS_OF)
    return date.fromisoformat(raw) if raw else None


def evidence_in_state(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [v for k, v in state.items() if k.startswith(EVIDENCE_PREFIX)]


def context_from_state(agent_name: str, state: Mapping[str, Any], tiers: TierTable) -> PolicyContext:
    """The typed policy context for a record made in this ADK session."""
    return PolicyContext(
        tiers=tiers,
        agent_name=agent_name,
        as_of=_as_of(state),
        scope=state.get(STATE_SCOPE),
        run_signals=tuple(state.get(STATE_SIGNALS) or ()),
        key_terms=tuple(state.get(STATE_KEY_TERMS) or ()),
        grounding={
            k.removeprefix(GROUNDING_PREFIX): GroundingSource.model_validate(v)
            for k, v in state.items()
            if k.startswith(GROUNDING_PREFIX)
        },
        session_quotes=tuple((r["signal_id"], r.get("quote", "")) for r in evidence_in_state(state)),
    )


def validate_evidence(
    agent_name: str, state: Mapping[str, Any], args: Mapping[str, Any], tiers: TierTable | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    """Judge record_evidence arguments against the policy. Returns (record, None) or (None, error)."""
    ctx = context_from_state(agent_name, state, tiers or default_reference().tiers)
    verdict = evaluate(EvidenceArgs.from_mapping(args), ctx)
    return verdict.record, verdict.reason


def record_evidence(
    signal_id: str,
    source: str,
    quote: str,
    rationale: str,
    tool_context: ToolContext,
    evidence_date: str | None = None,
    date_basis: str | None = None,
    level: str | None = None,
    value: float | None = None,
    value_basis: str | None = None,
    effective_date: str | None = None,
) -> dict[str, Any]:
    """Record one piece of evidence for a search signal. The engine scores it later.

    Args:
      signal_id: One of the signals this run covers (named in the user message):
        G1, G2, T1, T2 (geo/tariff agent) or G3, L1, L2 (logistics agent).
      source: The [src-xxxxxx] id shown next to the fact in the search results.
      quote: Words from the source (25 words or fewer) that justify the level or value.
      rationale: One sentence linking the quote to this specific key (name the country, item,
        HS code, lane or port). Required.
      evidence_date: A date written in the quote or in that source's search snippet, as
        YYYY-MM-DD. Use null if the text gives no date (the engine then treats it as stale).
        Never use today's date unless the text says it.
      date_basis: "published" if evidence_date is the source's publish date, "event" if it is the
        date of the event described. Required when evidence_date is set.
      level: For categorical signals (all except T1): one of low, medium, high, severe.
      value: For T1 only: the customs duty rate in percent exactly as written in the quote
        (e.g. 20 for "20% BCD"). Exclude VAT, GST and IGST. Never calculate or add rates.
      value_basis: For T1 only: "exact" for one stated rate, "range_max" for the highest rate of
        a range across sub-codes.
      effective_date: When the change takes or took effect, YYYY-MM-DD, if the source states it.
        Required for T2 when the source gives one. May be in the future.
    """
    state = tool_context.state.to_dict()
    record, err = validate_evidence(
        tool_context.agent_name,
        state,
        {
            "signal_id": signal_id,
            "source": source,
            "quote": quote,
            "rationale": rationale,
            "evidence_date": evidence_date,
            "date_basis": date_basis,
            "level": level,
            "value": value,
            "value_basis": value_basis,
            "effective_date": effective_date,
        },
    )
    if err or record is None:
        return _error(err or "rejected")
    record["retrieved_at"] = datetime.now(UTC).isoformat()
    record["record_id"] = uuid.uuid4().hex[:12]
    tool_context.state[EVIDENCE_PREFIX + record["record_id"]] = record

    result: dict[str, Any] = {
        "status": "recorded",
        "signal_id": record["signal_id"],
        "source_verified": record["source_verified"],
    }
    if record.get("level_warning"):
        result["warning"] = record["level_warning"]
    defn, as_of = SIGNALS[record["signal_id"]], _as_of(state)
    if record["evidence_date"] is None:
        result["note"] = "no date in the text, so the engine treats this as stale and ignores it"
    elif as_of and defn.stale_after_days is not None:
        age = (as_of - date.fromisoformat(record["evidence_date"])).days
        if age > defn.stale_after_days:
            result["note"] = (
                f"source is {age} days old; {defn.id} goes stale after "
                f"{defn.stale_after_days} days, so the engine will ignore it. "
                "Record a newer source if one exists."
            )
    return result
