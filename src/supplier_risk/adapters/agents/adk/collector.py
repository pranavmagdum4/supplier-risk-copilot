"""ADK agents behind the EvidenceCollector and BriefWriter ports.

Create one AdkAgents per run. It owns the run's ModelRuntime (the model-call concurrency cap and
counters); each key run gets a child runtime, so its calls are counted per key and in the run's
totals. Agents are built fresh for every key run (fresh = no parent, so no transfer tools).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from google.adk.agents import BaseAgent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from supplier_risk import config
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.grounding import sources_in_state
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.models import ModelRuntime
from supplier_risk.adapters.agents.adk.record_evidence import (
    STATE_AS_OF,
    STATE_KEY_TERMS,
    STATE_SCOPE,
    STATE_SEARCH_CALLS,
    STATE_SIGNALS,
    evidence_in_state,
)
from supplier_risk.adapters.agents.adk.reporting_agent import (
    DRAFT_STATE_KEY,
    SUMMARY_STATE_KEY,
    build_reporting_agent,
)
from supplier_risk.application.ports import BriefResult, KeyResult
from supplier_risk.domain.keys import KeyJob
from supplier_risk.domain.models import BriefDraft

log = logging.getLogger(__name__)
APP_NAME = "supplier_risk_copilot"

AgentFactory = Callable[[ModelRuntime], BaseAgent]


@dataclass
class AgentFactories:
    """Builders for fresh agent instances, each bound to the runtime it is given."""

    geo_tariff: AgentFactory = build_geo_tariff_agent
    logistics: AgentFactory = build_logistics_agent
    reporting: AgentFactory = build_reporting_agent


@dataclass
class AgentOutput:
    state: dict[str, Any]
    final_text: str
    model_version: str | None


async def run_agent_once(agent: BaseAgent, prompt: str, state: dict[str, Any]) -> AgentOutput:
    """One fresh session, one user message, through the ADK Runner."""
    sessions = InMemorySessionService()
    runner = Runner(app_name=APP_NAME, agent=agent, session_service=sessions)
    session = await sessions.create_session(app_name=APP_NAME, user_id="workflow", state=state)
    final_text, model_version = "", None
    try:
        async for event in runner.run_async(
            user_id="workflow",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
            run_config=RunConfig(max_llm_calls=config.MAX_LLM_CALLS_PER_AGENT_RUN),
        ):
            if event.error_message:
                log.warning("%s: %s", agent.name, event.error_message)
            if event.model_version:
                model_version = event.model_version
            if event.content and event.content.parts and event.is_final_response():
                final_text = "".join(p.text or "" for p in event.content.parts if not p.thought)
    finally:
        await runner.close()
    done = await sessions.get_session(app_name=APP_NAME, user_id="workflow", session_id=session.id)
    assert done is not None
    return AgentOutput(state=dict(done.state), final_text=final_text, model_version=model_version)


class AdkAgents:
    """EvidenceCollector and BriefWriter for one run."""

    def __init__(self, factories: AgentFactories | None = None, runtime: ModelRuntime | None = None) -> None:
        self.factories = factories or AgentFactories()
        self.runtime = runtime or ModelRuntime()
        self.models = {"fast": config.MODEL_FAST, "report": config.MODEL_REPORT}

    def usage(self) -> dict[str, int]:
        return self.runtime.stats.totals()

    async def collect(self, job: KeyJob, as_of: date) -> KeyResult:
        factory = {"geo": self.factories.geo_tariff, "logistics": self.factories.logistics}[job.agent]
        runtime = self.runtime.for_key()
        state: dict[str, Any] = {}
        try:
            out = await run_agent_once(
                factory(runtime),
                job.prompt,
                {
                    STATE_AS_OF: as_of.isoformat(),
                    STATE_SCOPE: job.scope,
                    STATE_SIGNALS: list(job.signals),
                    STATE_KEY_TERMS: job.terms,
                },
            )
            state = out.state
            result = KeyResult(job, evidence_in_state(state), sources_in_state(state))
        except Exception as exc:  # one failed key leaves its signals missing; the run goes on
            result = KeyResult(job, error=f"{job.scope}: {type(exc).__name__}: {str(exc)[:300]}")
        stats = runtime.stats
        result.log = {
            "scope": job.scope,
            "status": "failed" if result.error else "ok",
            "model_calls": stats.calls,
            "retries": stats.retries,
            "searches": state.get(STATE_SEARCH_CALLS, 0),
            "records": len(result.records),
            **({"error": result.error.split(": ", 1)[1][:120]} if result.error else {}),
        }
        return result

    async def write_brief(self, summary_json: str) -> BriefResult:
        try:
            out = await run_agent_once(
                self.factories.reporting(self.runtime),
                "Write the executive brief narrative.",
                {SUMMARY_STATE_KEY: summary_json},
            )
            raw = out.state.get(DRAFT_STATE_KEY) or out.final_text
            draft = BriefDraft.model_validate(raw) if isinstance(raw, dict) else BriefDraft.model_validate_json(raw)
            return BriefResult(draft, out.model_version, None)
        except Exception as exc:
            return BriefResult(None, None, f"reporting_agent: {type(exc).__name__}: {exc}")
