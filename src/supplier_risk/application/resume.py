"""Resume: retry only the key runs that failed, merge their evidence, re-score and re-write the brief."""

from supplier_risk import config
from supplier_risk.application.assessments import (
    Progress,
    add_stats,
    collect_keys,
    merge_results,
    scope_of_error,
    silent,
)
from supplier_risk.application.briefing import finish_brief
from supplier_risk.application.ports import BriefWriter, Clock, EvidenceCollector
from supplier_risk.application.revalidate import revalidate
from supplier_risk.domain.keys import build_jobs
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Run
from supplier_risk.domain.reference import ReferenceData


async def resume_assessment(
    run: Run,
    orders: list[SupplierOrder],
    *,
    collector: EvidenceCollector,
    brief_writer: BriefWriter,
    reference: ReferenceData,
    clock: Clock,
    max_concurrent: int = config.MAX_CONCURRENT_AGENT_RUNS,
    progress: Progress = silent,
) -> Run:
    """Keys that succeeded are never searched again. Runs saved before failed_scopes existed are
    resumed from the scopes named in their errors."""
    started, usage_before = clock.monotonic(), collector.usage()
    run, report = revalidate(run, orders, reference)  # saved records must pass today's rules too
    if report.rejected or report.restored or report.new_warnings:
        progress(
            f"revalidated: {len(report.rejected)} rejected, {len(report.restored)} restored, "
            f"{len(report.new_warnings)} new warning(s)"
        )
    failed = set(run.failed_scopes) or {scope_of_error(e) for e in run.errors if not e.startswith("reporting_agent")}
    ids = {s.supplier_id for s in run.suppliers}
    jobs = [
        j for j in build_jobs([so for so in orders if so.supplier_id in ids], run.as_of, reference) if j.scope in failed
    ]
    run.failed_scopes = [j.scope for j in jobs]
    progress(f"resuming {run.run_id}: {len(jobs)} failed key run(s) to retry, max {max_concurrent} concurrent")
    if jobs:
        merge_results(run, await collect_keys(jobs, collector, run.as_of, max_concurrent, progress))
    await finish_brief(run, brief_writer, progress)
    add_stats(run, clock.monotonic() - started, usage_before, collector.usage(), len(jobs) + 1)
    run.stats["resumes"] = run.stats.get("resumes", 0) + 1
    progress(f"✓ resume done: {len(jobs) - len(run.failed_scopes)} recovered, {len(run.failed_scopes)} still failed")
    return run
