"""run_full_assessment: a deterministic Python workflow. No LLM decides what runs.

1. Derive S1-S3, L3 from the CSV (engine/csv_signals.py).
2. Group suppliers by each signal's natural grain (see GRAINS): G1 by origin
   country, G2 by (country, item category), T1+T2 by (HS code, origin,
   destination), G3+L2 by lane, L1 by origin port.
3. Run one agent per key group through the ADK Runner, at most 2 at a time.
4. Fan key evidence out to every supplier sharing the key; verify each source
   against the run's grounding chunks.
5. Score with the engine, then run reporting_agent and render the brief.
"""

import asyncio
import json
import logging
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from google.adk.agents import BaseAgent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from supplier_risk.domain.csv_signals import derive_csv_evidence
from supplier_risk.domain.models import BriefDraft, Evidence, GroundingSource, Run
from supplier_risk.domain.scoring import rank_suppliers
from supplier_risk import config
from supplier_risk.adapters.agents.adk import models as llm
from supplier_risk.domain.brief import reconcile, render_brief, summary_json
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.reporting_agent import (
    DRAFT_STATE_KEY,
    SUMMARY_STATE_KEY,
    build_reporting_agent,
)
from supplier_risk.adapters.agents.adk.record_evidence import (
    GROUNDING_PREFIX,
    STATE_AS_OF,
    STATE_SCOPE,
    STATE_KEY_TERMS,
    STATE_SEARCH_CALLS,
    STATE_SIGNALS,
    evidence_in_state,
    validate_evidence,
)
from supplier_risk.domain.policy.text import normalize_quote
from supplier_risk.adapters.agents.adk.grounding import sources_in_state
from supplier_risk.adapters.sources.csv.supplier_source import Row, lane_for, to_ref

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
    agent: str  # "geo" or "logistics"
    scope: str  # e.g. "country|Taiwan"
    signals: tuple[str, ...]  # what this run may record
    prompt: str
    rows: list[Row]
    terms: list[str] = field(default_factory=list)  # names that count as naming this key


@dataclass
class ScopeResult:
    job: ScopeJob
    records: list[dict] = field(default_factory=list)
    sources: list[GroundingSource] = field(default_factory=list)
    error: str | None = None
    log: dict = field(default_factory=dict)  # calls made by this key run


# --- Keys ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Grain:
    """Each signal is gathered once per key at its natural grain, then shared by every supplier with that key."""

    name: str
    agent: str
    signals: tuple[str, ...]
    key: Callable[[Row], tuple[str, ...]]
    describe: Callable[[tuple[str, ...], list[Row]], str]
    terms: Callable[[tuple[str, ...], list[Row]], list[str]]


def _ports(members: list[Row]) -> str:
    return ", ".join(sorted({m["origin_port"] for m in members}))


def _country(name: str) -> list[str]:
    return config.COUNTRY_ALIASES.get(name, [name])


def _items(members: list[Row]) -> list[str]:
    return [a for item in sorted({m["item_category"] for m in members})
            for a in config.ITEM_ALIASES.get(item, [item])]


def _hs(code: str) -> list[str]:
    return [code, f"{code[:4]}.{code[4:]}", f"{code[:4]} {code[4:]}"] if len(code) == 6 else [code]


def _port(name: str) -> list[str]:
    return config.PORT_ALIASES.get(name, [name])


def _unique(terms: list[str]) -> list[str]:
    return list(dict.fromkeys(terms))


def _lane_terms(key: tuple[str, ...], members: list[Row]) -> list[str]:
    """Places on the lane's route (config.LANE_ROUTES); countries expand to their aliases."""
    origin, dest = members[0]["origin_country"], members[0]["destination_country"]
    route = config.LANE_ROUTES.get((origin, dest))
    if route is None:  # unknown lane: fall back to its endpoints and origin ports
        route = [origin, *sorted({m["origin_port"] for m in members}), dest]
    expanded = [a for place in route
                for a in (config.COUNTRY_ALIASES.get(place) or config.PORT_ALIASES.get(place) or [place])]
    return _unique(expanded)


GRAINS: tuple[Grain, ...] = (
    Grain("country", "geo", ("G1",), lambda r: (r["origin_country"],),
          lambda k, m: f"Origin country: {k[0]}.",
          lambda k, m: _country(k[0])),
    Grain("country_item", "geo", ("G2",), lambda r: (r["origin_country"], r["item_category"]),
          lambda k, m: (f"Origin country: {k[0]}. Item category: {k[1]} "
                        f"(HS {', '.join(sorted({x['hs_code'] for x in m}))})."),
          lambda k, m: _unique([*_country(k[0]), *_items(m)])),
    Grain("tariff", "geo", ("T1", "T2"),
          lambda r: (r["hs_code"], r["origin_country"], r["destination_country"]),
          lambda k, m: (f"HS code: {k[0]} ({', '.join(sorted({x['item_category'] for x in m}))}). "
                        f"Origin country: {k[1]}. Destination country: {k[2]}."),
          lambda k, m: _unique([*_hs(k[0]), *_items(m), *_country(k[1]), *_country(k[2])])),
    Grain("lane", "logistics", ("G3", "L2"), lambda r: (lane_for(r),),
          lambda k, m: f"Shipping lane: {k[0]} (origin ports: {_ports(m)}).",
          _lane_terms),
    Grain("port", "logistics", ("L1",), lambda r: (r["origin_port"],),
          lambda k, m: f"Origin port: {k[0]} ({', '.join(sorted({x['origin_country'] for x in m}))}).",
          lambda k, m: _port(k[0])),
)


def build_jobs(rows: list[Row], as_of: date, grains: tuple[Grain, ...] = GRAINS) -> list[ScopeJob]:
    jobs = []
    for g in grains:
        groups: dict[tuple[str, ...], list[Row]] = {}
        for r in rows:
            groups.setdefault(g.key(r), []).append(r)
        for key, members in groups.items():
            prompt = (f"Assessment date: {as_of}. {g.describe(key, members)} "
                      f"Signals for this run: {', '.join(g.signals)}. Record only these.")
            jobs.append(ScopeJob(g.agent, "|".join((g.name, *key)), g.signals, prompt, members,
                                 g.terms(key, members)))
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
        counter = llm.CallStats()
        token = llm.RUN_STATS.set(counter)  # nested ADK tasks inherit this context
        state: dict[str, Any] = {}
        try:
            out = await run_agent_once(factory(), job.prompt,
                                       {STATE_AS_OF: as_of.isoformat(), STATE_SCOPE: job.scope,
                                        STATE_SIGNALS: list(job.signals), STATE_KEY_TERMS: job.terms})
            state = out.state
            result = ScopeResult(job, evidence_in_state(state), sources_in_state(state))
        except Exception as exc:  # one failed key leaves its signals missing; the run goes on
            result = ScopeResult(job, error=f"{job.scope}: {type(exc).__name__}: {str(exc)[:300]}")
        finally:
            llm.RUN_STATS.reset(token)
    result.log = {"scope": job.scope, "status": "failed" if result.error else "ok",
                  "model_calls": counter.calls, "retries": counter.retries,
                  "searches": state.get(STATE_SEARCH_CALLS, 0), "records": len(result.records),
                  **({"error": result.error.split(": ", 1)[1][:120]} if result.error else {})}
    mark = "✗" if result.error else "✓"
    progress(f"{mark} {job.scope}: {len(result.records)} evidence, {len(result.sources)} sources, "
             f"{counter.calls} model calls ({result.log['searches']} searches, {counter.retries} retries)"
             + (f" — {result.log['error']}" if result.error else ""))
    return result


def drop_duplicate_quotes(results: list[ScopeResult], seen: dict[str, str] | None = None) -> list[str]:
    """Each quote may support one record per run. record_evidence enforces this within an agent
    run; across runs (and against evidence already in the run when resuming), the first record
    keeps the quote and later copies are dropped."""
    seen = dict(seen or {})
    warnings = []
    for r in results:
        kept = []
        for rec in r.records:
            q = normalize_quote(rec["quote"])
            if q in seen:
                warnings.append(f"dropped {rec['signal_id']} for {r.job.scope}: quote already used by {seen[q]}")
                continue
            seen[q] = f"{rec['signal_id']} for {r.job.scope}"
            kept.append(rec)
        r.records = kept
    return warnings


def fan_out(result: ScopeResult, grounded_uris: set[str]) -> list[Evidence]:
    """Copy each key-level record to every supplier sharing the key (same record_id for all)."""
    out = []
    for rec in result.records:
        for row in result.job.rows:
            out.append(Evidence(
                supplier_id=row["supplier_id"], record_id=rec["record_id"], signal_id=rec["signal_id"],
                value=rec.get("value"), level=rec.get("level"), quote=rec["quote"],
                source=rec["source"], evidence_date=rec["evidence_date"],
                effective_date=rec.get("effective_date"), date_basis=rec.get("date_basis"),
                value_basis=rec.get("value_basis"), rationale=rec.get("rationale"),
                level_warning=rec.get("level_warning"),
                retrieved_at=rec["retrieved_at"], source_title=rec.get("source_title"),
                source_domain=rec.get("source_domain"), source_tier=rec.get("source_tier"),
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


def scope_of_error(error: str) -> str:
    return error.split(": ", 1)[0]


async def search_scopes(jobs: list[ScopeJob], factories: AgentFactories, as_of: date,
                        max_concurrent: int, progress: Callable[[str], None]) -> list[ScopeResult]:
    limit = asyncio.Semaphore(max_concurrent)
    factory_for = {"geo": factories.geo_tariff, "logistics": factories.logistics}
    return list(await asyncio.gather(*(run_scope(j, factory_for[j.agent], as_of, limit, progress) for j in jobs)))


def merge_results(run: Run, results: list[ScopeResult]) -> None:
    """Merge key-run results into the run: sources, de-duplicated evidence, errors, call log, scores."""
    sources = {s.source_id: s for s in run.grounding_sources}
    for r in results:
        for s in r.sources:
            prior = sources.get(s.source_id)
            sources[s.source_id] = s if prior is None else prior.model_copy(
                update={"snippets": list(dict.fromkeys([*prior.snippets, *s.snippets]))})
    grounded_uris = {s.uri for s in sources.values()}
    existing = {normalize_quote(e.quote): f"{e.signal_id} for {e.scope}"
                for e in run.evidence if not e.source.startswith("csv:") and e.status != "rejected"}
    run.warnings += drop_duplicate_quotes(results, existing)
    for r in results:
        run.evidence += fan_out(r, grounded_uris)
    run.grounding_sources = sorted(sources.values(), key=lambda s: s.source_id)

    retried = {r.job.scope for r in results}
    still_failed = [r.job.scope for r in results if r.error]
    run.failed_scopes = [s for s in run.failed_scopes if s not in retried] + still_failed
    run.errors = [e for e in run.errors if scope_of_error(e) not in retried and not e.startswith("reporting_agent")]
    run.errors += [r.error for r in results if r.error]
    run.call_log += [r.log for r in results]
    run.scores = rank_suppliers(run.suppliers, run.evidence, run.as_of)


async def finish_brief(run: Run, factories: AgentFactories, progress: Callable[[str], None]) -> None:
    progress("→ reporting_agent")
    draft, model_version, err = await write_brief(run, factories.reporting)
    if err:
        run.errors.append(err)
    if model_version:
        run.models["report_used"] = model_version
    narratives, warnings = reconcile(draft, run.scores)
    evidence_warnings = [w for w in run.warnings if w.startswith(EVIDENCE_WARNING_PREFIXES)]
    run.brief_draft, run.warnings = draft, evidence_warnings + warnings
    run.brief_markdown = render_brief(run, draft, narratives)


def _add_stats(run: Run, started: float, before: llm.CallStats, agent_runs: int) -> None:
    delta = {"duration_s": round(time.monotonic() - started, 1), "agent_runs": agent_runs,
             **llm.STATS.since(before)}
    for k, v in delta.items():
        run.stats[k] = round(run.stats.get(k, 0) + v, 1)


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
    started, calls_before = time.monotonic(), llm.STATS.snapshot()
    suppliers = [to_ref(r) for r in rows]
    run = Run(run_id=run_id or now.strftime("%Y%m%dT%H%M%SZ"), as_of=as_of, created_at=now,
              suppliers=suppliers, evidence=[e for r in rows for e in derive_csv_evidence(r, as_of, now)],
              scores=[], models={"fast": config.MODEL_FAST, "report": config.MODEL_REPORT})

    jobs = build_jobs(rows, as_of)
    progress(f"{len(rows)} supplier(s) → {len(jobs)} agent run(s) covering "
             f"{sum(len(j.signals) for j in jobs)} (signal, key) scopes, max {max_concurrent} concurrent")
    merge_results(run, await search_scopes(jobs, factories, as_of, max_concurrent, progress))
    await finish_brief(run, factories, progress)
    _add_stats(run, started, calls_before, len(jobs) + 1)
    progress(f"✓ done in {run.stats['duration_s']}s: {run.stats['model_calls']} model calls, "
             f"{run.stats['retries']} retries, {run.stats['fallbacks']} fallbacks; "
             f"{len(run.failed_scopes)} key run(s) failed")
    return run


async def resume_assessment(
    run: Run,
    rows: list[Row],
    *,
    factories: AgentFactories | None = None,
    max_concurrent: int = config.MAX_CONCURRENT_AGENT_RUNS,
    progress: Callable[[str], None] = _stderr,
) -> Run:
    """Retry only the key runs that failed, merge their evidence, re-score and re-write the brief.

    Keys that succeeded are never searched again. Runs saved before failed_scopes existed are
    resumed from the scopes named in their errors.
    """
    factories = factories or AgentFactories()
    started, calls_before = time.monotonic(), llm.STATS.snapshot()
    run, report = revalidate(run, rows)  # saved records must pass today's validators too
    if report.rejected or report.restored or report.new_warnings:
        progress(f"revalidated: {len(report.rejected)} rejected, {len(report.restored)} restored, "
                 f"{len(report.new_warnings)} new warning(s)")
    failed = set(run.failed_scopes) or {scope_of_error(e) for e in run.errors
                                        if not e.startswith("reporting_agent")}
    ids = {s.supplier_id for s in run.suppliers}
    jobs = [j for j in build_jobs([r for r in rows if r["supplier_id"] in ids], run.as_of) if j.scope in failed]
    run.failed_scopes = [j.scope for j in jobs]
    progress(f"resuming {run.run_id}: {len(jobs)} failed key run(s) to retry, max {max_concurrent} concurrent")
    if jobs:
        merge_results(run, await search_scopes(jobs, factories, run.as_of, max_concurrent, progress))
    await finish_brief(run, factories, progress)
    _add_stats(run, started, calls_before, len(jobs) + 1)
    run.stats["resumes"] = run.stats.get("resumes", 0) + 1
    progress(f"✓ resume done: {len(jobs) - len(run.failed_scopes)} recovered, "
             f"{len(run.failed_scopes)} still failed")
    return run


# --- Revalidation: today's validators over saved evidence, no model calls -------------------------

AGENT_NAMES = {"geo": "geo_tariff_agent", "logistics": "logistics_agent"}
EVIDENCE_WARNING_PREFIXES = ("dropped ", "rejected ")


@dataclass
class RevalidationReport:
    rejected: list[tuple[Evidence, str]] = field(default_factory=list)  # newly rejected, key level
    restored: list[Evidence] = field(default_factory=list)  # previously rejected, now valid
    new_warnings: list[tuple[Evidence, str]] = field(default_factory=list)


def _validation_args(e: Evidence, source: str) -> dict[str, Any]:
    return {"signal_id": e.signal_id, "source": source, "quote": e.quote, "rationale": e.rationale,
            "evidence_date": e.evidence_date.isoformat() if e.evidence_date else None,
            "date_basis": e.date_basis, "level": e.level,
            "value": None if isinstance(e.value, bool) else e.value, "value_basis": e.value_basis,
            "effective_date": e.effective_date.isoformat() if e.effective_date else None}


def revalidate(run: Run, rows: list[Row]) -> tuple[Run, RevalidationReport]:
    """Re-run every current validator over the run's saved search evidence, without Gemini.

    Each key-level record is checked in the state its agent run had: as_of, scope, the run's
    signals and key terms, and its source's grounding lines. Records that fail are marked
    status="rejected" (scored like missing); warnings are attached; tiers are recomputed. A
    quote already used by an earlier valid record is rejected. Scores are recomputed.
    """
    run = run.model_copy(deep=True)
    ids = {s.supplier_id for s in run.suppliers}
    jobs = {j.scope: j for j in build_jobs([r for r in rows if r["supplier_id"] in ids], run.as_of)}
    by_uri = {g.uri: g for g in run.grounding_sources}
    report = RevalidationReport()

    records: dict[str, Evidence] = {}
    for e in run.evidence:
        if not e.source.startswith("csv:"):
            records.setdefault(e.record_id or f"{e.scope}|{e.signal_id}|{e.quote}", e)
    outcome: dict[str, dict[str, Any]] = {}
    used_quotes: dict[str, str] = {}
    for key, e in sorted(records.items(), key=lambda kv: kv[1].retrieved_at):
        job = jobs.get(e.scope or "")
        state: dict[str, Any] = {STATE_AS_OF: run.as_of.isoformat(), STATE_SCOPE: e.scope}
        if job:
            state[STATE_SIGNALS], state[STATE_KEY_TERMS] = list(job.signals), job.terms
        g = by_uri.get(e.source)
        if g:
            state[GROUNDING_PREFIX + g.source_id] = g.model_dump()
        rec, err = validate_evidence(AGENT_NAMES.get(job.agent, "") if job else "", state,
                                     _validation_args(e, g.source_id if g else e.source))
        if err is None:
            nq = normalize_quote(e.quote)
            if nq in used_quotes:
                err = f"quote already used by {used_quotes[nq]}"
            else:
                used_quotes[nq] = f"{e.signal_id} for {e.scope}"
        new = {"status": "rejected" if err else "ok", "rejection_reason": err,
               "level_warning": rec.get("level_warning") if rec else e.level_warning,
               "source_tier": rec["source_tier"] if rec else e.source_tier}
        outcome[key] = new
        if err and e.status != "rejected":
            report.rejected.append((e, err))
        elif not err and e.status == "rejected":
            report.restored.append(e)
        if new["level_warning"] and not e.level_warning:
            report.new_warnings.append((e, new["level_warning"]))

    updated = []
    for e in run.evidence:
        key = e.record_id or f"{e.scope}|{e.signal_id}|{e.quote}"
        updated.append(e.model_copy(update=outcome[key]) if key in outcome else e)
    run.evidence = updated
    run.warnings = [w for w in run.warnings if not w.startswith("rejected ")] + [
        f"rejected {e.signal_id} for {e.scope}: {o['rejection_reason']}"
        for key, o in outcome.items() if o["status"] == "rejected" for e in [records[key]]]
    run.scores = rank_suppliers(run.suppliers, run.evidence, run.as_of)
    return run, report


def rerender(run: Run) -> Run:
    """Re-render the brief from saved prose and fresh engine scores (no model calls)."""
    narratives, warnings = reconcile(run.brief_draft, run.scores)
    kept = [w for w in run.warnings if w.startswith(EVIDENCE_WARNING_PREFIXES)]  # survive replay
    return run.model_copy(update={"warnings": kept + warnings,
                                  "brief_markdown": render_brief(run, run.brief_draft, narratives)})


def evidence_json(run: Run, search_only: bool = True) -> str:
    items = [e.model_dump(mode="json") for e in run.evidence
             if not (search_only and e.source.startswith("csv:"))]
    return json.dumps(items, indent=2, ensure_ascii=False)
