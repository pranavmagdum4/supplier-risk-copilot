"""Write and render the executive brief. The engine wins: prose can't change a score (domain/brief.py)."""

from collections.abc import Callable

from supplier_risk.application.ports import BriefWriter
from supplier_risk.domain.brief import reconcile, render_brief, summary_json
from supplier_risk.domain.models import Run

# Evidence warnings survive re-rendering; brief warnings are recomputed each time.
EVIDENCE_WARNING_PREFIXES = ("dropped ", "rejected ")


async def finish_brief(run: Run, writer: BriefWriter, progress: Callable[[str], None]) -> None:
    """Ask the writer for a narrative, reconcile it with the engine, render the brief into the run."""
    progress("→ reporting_agent")
    result = await writer.write_brief(summary_json(run))
    if result.error:
        run.errors.append(result.error)
    if result.model_version:
        run.models["report_used"] = result.model_version
    narratives, warnings = reconcile(result.draft, run.scores)
    evidence_warnings = [w for w in run.warnings if w.startswith(EVIDENCE_WARNING_PREFIXES)]
    run.brief_draft, run.warnings = result.draft, evidence_warnings + warnings
    run.brief_markdown = render_brief(run, result.draft, narratives)


def rerender(run: Run) -> Run:
    """Re-render the brief from saved prose and fresh engine scores (no model calls)."""
    narratives, warnings = reconcile(run.brief_draft, run.scores)
    kept = [w for w in run.warnings if w.startswith(EVIDENCE_WARNING_PREFIXES)]  # survive replay
    return run.model_copy(update={"warnings": kept + warnings,
                                  "brief_markdown": render_brief(run, run.brief_draft, narratives)})  # fmt: skip
