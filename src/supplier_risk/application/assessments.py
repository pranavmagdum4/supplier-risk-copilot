"""Run assessment: a deterministic workflow. No LLM decides what runs.

1. Derive S1-S3, L3 from the suppliers' master data (domain/csv_signals.py).
2. Plan one job per evidence key at each signal's natural grain (domain/keys.py).
3. Collect each key through the EvidenceCollector port, at most `max_concurrent` at a time
   (in process; a durable queue comes in M2).
4. Fan key evidence out to every supplier sharing the key; mark sources verified against the
   run's grounding chunks; drop quotes already used by another record.
5. Score with the engine, then write and render the brief (application/briefing.py).
"""

import asyncio
from collections.abc import Callable
from datetime import date

from supplier_risk import config
from supplier_risk.application.briefing import finish_brief
from supplier_risk.application.ports import BriefWriter, Clock, EvidenceCollector, KeyResult
from supplier_risk.domain.csv_signals import derive_csv_evidence, to_ref
from supplier_risk.domain.keys import KeyJob, build_jobs
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Evidence, Run
from supplier_risk.domain.policy.rules import quote_not_reused_in_run
from supplier_risk.domain.policy.text import normalize_quote
from supplier_risk.domain.reference import ReferenceData
from supplier_risk.domain.scoring import rank_suppliers

Progress = Callable[[str], None]


def silent(_: str) -> None:
    pass


# --- Collecting keys ------------------------------------------------------------------------------


async def _collect_one(
    job: KeyJob, collector: EvidenceCollector, as_of: date, limit: asyncio.Semaphore, progress: Progress
) -> KeyResult:
    async with limit:
        progress(f"→ {job.scope}")
        result = await collector.collect(job, as_of)
    log = result.log
    mark = "✗" if result.error else "✓"
    progress(
        f"{mark} {job.scope}: {len(result.records)} evidence, {len(result.sources)} sources, "
        f"{log['model_calls']} model calls ({log['searches']} searches, {log['retries']} retries)"
        + (f" — {log['error']}" if result.error else "")
    )
    return result


async def collect_keys(
    jobs: list[KeyJob], collector: EvidenceCollector, as_of: date, max_concurrent: int, progress: Progress
) -> list[KeyResult]:
    limit = asyncio.Semaphore(max_concurrent)
    return list(await asyncio.gather(*(_collect_one(j, collector, as_of, limit, progress) for j in jobs)))


# --- Merging key results into the run -----------------------------------------------------------------


def drop_duplicate_quotes(results: list[KeyResult], seen: dict[str, str] | None = None) -> list[str]:
    """Each quote may support one record per run (rule QUOTE_NOT_REUSED_IN_RUN). record_evidence
    enforces this within an agent run; across runs (and against evidence already in the run when
    resuming), the first record keeps the quote and later copies are dropped."""
    seen = dict(seen or {})
    warnings = []
    for r in results:
        kept = []
        for rec in r.records:
            outcome = quote_not_reused_in_run(rec["quote"], seen)
            if outcome.kind == "reject":
                warnings.append(f"dropped {rec['signal_id']} for {r.job.scope}: {outcome.reason}")
                continue
            seen[normalize_quote(rec["quote"])] = f"{rec['signal_id']} for {r.job.scope}"
            kept.append(rec)
        r.records = kept
    return warnings


def fan_out(result: KeyResult, grounded_uris: set[str]) -> list[Evidence]:
    """Copy each key-level record to every supplier sharing the key (same record_id for all)."""
    out = []
    for rec in result.records:
        for so in result.job.orders:
            out.append(
                Evidence(
                    supplier_id=so.supplier_id,
                    record_id=rec["record_id"],
                    signal_id=rec["signal_id"],
                    value=rec.get("value"),
                    level=rec.get("level"),
                    quote=rec["quote"],
                    source=rec["source"],
                    evidence_date=rec["evidence_date"],
                    effective_date=rec.get("effective_date"),
                    date_basis=rec.get("date_basis"),
                    value_basis=rec.get("value_basis"),
                    rationale=rec.get("rationale"),
                    level_warning=rec.get("level_warning"),
                    retrieved_at=rec["retrieved_at"],
                    source_title=rec.get("source_title"),
                    source_domain=rec.get("source_domain"),
                    source_tier=rec.get("source_tier"),
                    source_verified=rec["source"] in grounded_uris,
                    scope=result.job.scope,
                )
            )
    return out


def scope_of_error(error: str) -> str:
    return error.split(": ", 1)[0]


def merge_results(run: Run, results: list[KeyResult]) -> None:
    """Merge key-run results into the run: sources, de-duplicated evidence, errors, call log, scores."""
    sources = {s.source_id: s for s in run.grounding_sources}
    for r in results:
        for s in r.sources:
            prior = sources.get(s.source_id)
            sources[s.source_id] = (
                s
                if prior is None
                else prior.model_copy(update={"snippets": list(dict.fromkeys([*prior.snippets, *s.snippets]))})
            )
    grounded_uris = {s.uri for s in sources.values()}
    existing = {
        normalize_quote(e.quote or ""): f"{e.signal_id} for {e.scope}"
        for e in run.evidence
        if not e.source.startswith("csv:") and e.status != "rejected"
    }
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


def add_stats(
    run: Run, seconds: float, usage_before: dict[str, int], usage_after: dict[str, int], agent_runs: int
) -> None:
    delta = {
        "duration_s": round(seconds, 1),
        "agent_runs": agent_runs,
        **{k: usage_after[k] - usage_before.get(k, 0) for k in usage_after},
    }
    for k, v in delta.items():
        run.stats[k] = round(run.stats.get(k, 0) + v, 1)


# --- The use case --------------------------------------------------------------------------------------


async def run_assessment(
    orders: list[SupplierOrder],
    as_of: date,
    *,
    collector: EvidenceCollector,
    brief_writer: BriefWriter,
    reference: ReferenceData,
    clock: Clock,
    run_id: str | None = None,
    max_concurrent: int = config.MAX_CONCURRENT_AGENT_RUNS,
    progress: Progress = silent,
) -> Run:
    now = clock.now()
    started, usage_before = clock.monotonic(), collector.usage()
    suppliers = [to_ref(so) for so in orders]
    run = Run(
        run_id=run_id or now.strftime("%Y%m%dT%H%M%SZ"),
        as_of=as_of,
        created_at=now,
        suppliers=suppliers,
        evidence=[e for so in orders for e in derive_csv_evidence(so, as_of, now)],
        scores=[],
        models=dict(collector.models),
    )

    jobs = build_jobs(orders, as_of, reference)
    progress(
        f"{len(orders)} supplier(s) → {len(jobs)} agent run(s) covering "
        f"{sum(len(j.signals) for j in jobs)} (signal, key) scopes, max {max_concurrent} concurrent"
    )
    merge_results(run, await collect_keys(jobs, collector, as_of, max_concurrent, progress))
    await finish_brief(run, brief_writer, progress)
    add_stats(run, clock.monotonic() - started, usage_before, collector.usage(), len(jobs) + 1)
    progress(
        f"✓ done in {run.stats['duration_s']}s: {run.stats['model_calls']} model calls, "
        f"{run.stats['retries']} retries, {run.stats['fallbacks']} fallbacks; "
        f"{len(run.failed_scopes)} key run(s) failed"
    )
    return run
