"""run_full_assessment: a deterministic Python workflow. No LLM decides what runs.

1. Derive S1-S3, L3 from the CSV (engine/csv_signals.py).
2. Dedupe sourcing keys: (origin_country, hs_code, destination_country) for
   geo_tariff_agent and (origin_port, lane) for logistics_agent.
3. Run each agent once per key through the ADK Runner, at most 2 at a time.
4. Fan key evidence out to every supplier sharing the key; verify each source
   against the run's grounding chunks.
5. Score with the engine, then run reporting_agent and render the brief.
"""

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from google.adk.agents import BaseAgent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from engine.csv_signals import derive_csv_evidence
from engine.models import BriefDraft, Evidence, GroundingSource, Run
from engine.scoring import rank_suppliers
from supplier_risk_copilot import config
from supplier_risk_copilot.brief import reconcile, render_brief, summary_json
from supplier_risk_copilot.sub_agents.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk_copilot.sub_agents.logistics_agent import build_logistics_agent
from supplier_risk_copilot.sub_agents.reporting_agent import (
    DRAFT_STATE_KEY,
    SUMMARY_STATE_KEY,
    build_reporting_agent,
)
from supplier_risk_copilot.tools.evidence_store import STATE_AS_OF, STATE_SCOPE, evidence_in_state
from supplier_risk_copilot.tools.grounding import sources_in_state
from supplier_risk_copilot.tools.supplier_data import Row, lane_for, to_ref

log = logging.getLogger(__name__)
APP_NAME = "supplier_risk_copilot"


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


@dataclass
class AgentFactories:
    """Builders for fresh agent instances (fresh = no parent, so no transfer tools)."""

    geo_tariff: Callable[[], BaseAgent] = build_geo_tariff_agent
    logistics: Callable[[], BaseAgent] = build_logistics_agent
    reporting: Callable[[], BaseAgent] = build_reporting_agent


@dataclass
class ScopeJob:
    kind: str  # "geo" or "logistics"
    scope: str  # e.g. "geo|Taiwan|851762|India"
    prompt: str
    rows: list[Row]


@dataclass
class ScopeResult:
    job: ScopeJob
    records: list[dict] = field(default_factory=list)
    sources: list[GroundingSource] = field(default_factory=list)
    error: str | None = None


# --- Keys ------------------------------------------------------------------------------


def geo_jobs(rows: list[Row], as_of: date) -> list[ScopeJob]:
    groups: dict[tuple[str, str, str], list[Row]] = {}
    for r in rows:
        groups.setdefault((r["origin_country"], r["hs_code"], r["destination_country"]), []).append(r)
    jobs = []
    for (country, hs, dest), members in groups.items():
        items = ", ".join(sorted({m["item_category"] for m in members}))
        prompt = (f"Assessment date: {as_of}. Origin country: {country}. Item category: {items}. "
                  f"HS code: {hs}. Destination country: {dest}. Collect evidence for G1, G2, G3, T1, T2.")
        jobs.append(ScopeJob("geo", f"geo|{country}|{hs}|{dest}", prompt, members))
    return jobs


def logistics_jobs(rows: list[Row], as_of: date) -> list[ScopeJob]:
    groups: dict[tuple[str, str], list[Row]] = {}
    for r in rows:
        groups.setdefault((r["origin_port"], lane_for(r)), []).append(r)
    jobs = []
    for (port, lane), members in groups.items():
        prompt = (f"Assessment date: {as_of}. Origin port: {port}. Shipping lane: {lane}. "
                  "Collect evidence for L1 and L2.")
        jobs.append(ScopeJob("logistics", f"logistics|{port}|{lane}", prompt, members))
    return jobs


# --- Running agents -----------------------------------------------------------------------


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
            user_id="workflow", session_id=session.id,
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
    return AgentOutput(state=dict(done.state), final_text=final_text, model_version=model_version)


async def run_scope(job: ScopeJob, factory: Callable[[], BaseAgent], as_of: date,
                    limit: asyncio.Semaphore, progress: Callable[[str], None]) -> ScopeResult:
    async with limit:
        progress(f"→ {job.scope}")
        try:
            out = await run_agent_once(factory(), job.prompt,
                                       {STATE_AS_OF: as_of.isoformat(), STATE_SCOPE: job.scope})
        except Exception as exc:  # one failed key leaves its signals missing; the run goes on
            progress(f"✗ {job.scope}: {type(exc).__name__}: {exc}")
            return ScopeResult(job, error=f"{job.scope}: {type(exc).__name__}: {exc}")
    result = ScopeResult(job, evidence_in_state(out.state), sources_in_state(out.state))
    progress(f"✓ {job.scope}: {len(result.records)} evidence, {len(result.sources)} sources")
    return result


def fan_out(result: ScopeResult, grounded_uris: set[str]) -> list[Evidence]:
    """Copy each key-level record to every supplier sharing the key."""
    out = []
    for rec in result.records:
        for row in result.job.rows:
            out.append(Evidence(
                supplier_id=row["supplier_id"], signal_id=rec["signal_id"],
                value=rec.get("value"), level=rec.get("level"), quote=rec["quote"],
                source=rec["source"], evidence_date=rec["evidence_date"],
                retrieved_at=rec["retrieved_at"], source_title=rec.get("source_title"),
                source_domain=rec.get("source_domain"),
                source_verified=rec["source"] in grounded_uris,
                scope=result.job.scope,
            ))
    return out


async def write_brief(run: Run, factory: Callable[[], BaseAgent]) -> tuple[BriefDraft | None, str | None, str | None]:
    """Returns (draft, model_version, error)."""
    try:
        out = await run_agent_once(factory(), "Write the executive brief narrative.",
                                   {SUMMARY_STATE_KEY: summary_json(run)})
        raw = out.state.get(DRAFT_STATE_KEY) or out.final_text
        draft = (BriefDraft.model_validate(raw) if isinstance(raw, dict)
                 else BriefDraft.model_validate_json(raw))
        return draft, out.model_version, None
    except Exception as exc:
        return None, None, f"reporting_agent: {type(exc).__name__}: {exc}"


# --- The workflow ------------------------------------------------------------------------------


async def run_assessment(
    rows: list[Row],
    as_of: date,
    *,
    run_id: str | None = None,
    factories: AgentFactories | None = None,
    max_concurrent: int = config.MAX_CONCURRENT_AGENT_RUNS,
    progress: Callable[[str], None] = _stderr,
) -> Run:
    factories = factories or AgentFactories()
    now = datetime.now(timezone.utc)
    run_id = run_id or now.strftime("%Y%m%dT%H%M%SZ")

    evidence: list[Evidence] = [e for r in rows for e in derive_csv_evidence(r, as_of, now)]

    jobs = geo_jobs(rows, as_of) + logistics_jobs(rows, as_of)
    progress(f"{len(rows)} supplier(s) → {len(jobs)} unique search scope(s), max {max_concurrent} concurrent")
    limit = asyncio.Semaphore(max_concurrent)
    factory_for = {"geo": factories.geo_tariff, "logistics": factories.logistics}
    results = await asyncio.gather(*(run_scope(j, factory_for[j.kind], as_of, limit, progress) for j in jobs))

    sources = {s.source_id: s for r in results for s in r.sources}
    grounded_uris = {s.uri for s in sources.values()}
    for r in results:
        evidence += fan_out(r, grounded_uris)

    run = Run(
        run_id=run_id, as_of=as_of, created_at=now,
        suppliers=[to_ref(r) for r in rows], evidence=evidence,
        scores=rank_suppliers([to_ref(r) for r in rows], evidence, as_of),
        models={"fast": config.MODEL_FAST, "report": config.MODEL_REPORT},
        grounding_sources=sorted(sources.values(), key=lambda s: s.source_id),
        errors=[r.error for r in results if r.error],
    )

    progress("→ reporting_agent")
    draft, model_version, err = await write_brief(run, factories.reporting)
    if err:
        run.errors.append(err)
    if model_version:
        run.models["report_used"] = model_version
    narratives, warnings = reconcile(draft, run.scores)
    run.brief_draft, run.warnings = draft, warnings
    run.brief_markdown = render_brief(run, draft, narratives)
    progress("✓ done")
    return run


def rerender(run: Run) -> Run:
    """Re-render the brief from saved prose and fresh engine scores (no model calls)."""
    narratives, warnings = reconcile(run.brief_draft, run.scores)
    return run.model_copy(update={"warnings": warnings,
                                  "brief_markdown": render_brief(run, run.brief_draft, narratives)})


def evidence_json(run: Run, search_only: bool = True) -> str:
    items = [e.model_dump(mode="json") for e in run.evidence
             if not (search_only and e.source.startswith("csv:"))]
    return json.dumps(items, indent=2, ensure_ascii=False)
