"""Coordinator tools: read-only views of the latest saved run, and the full assessment trigger."""

from collections.abc import Callable
from typing import Any

from google.adk.tools import ToolContext

from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.agents.adk.reporting_agent import SUMMARY_STATE_KEY
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.application.assessments import run_assessment
from supplier_risk.application.ports import Clock, SupplierSource
from supplier_risk.domain.brief import ranking_table, summary_json


def coordinator_tools(repo: FileRunRepository, source: SupplierSource, clock: Clock) -> list[Callable[..., Any]]:
    """[run_full_assessment, get_ranking, get_supplier_breakdown] as ADK function tools."""

    async def run_full_assessment(tool_context: ToolContext, supplier_ids: list[str] | None = None) -> dict[str, Any]:
        """Run the full supplier risk assessment: search evidence, engine scores, executive brief.

        This is a fixed Python workflow and takes several minutes. It saves runs/<run_id>.json.

        Args:
          supplier_ids: Optional list of supplier ids to assess, e.g. ["SUP-002"]. Omit for all suppliers.
        """
        orders = source.orders()
        if supplier_ids:
            orders = [so for so in orders if so.supplier_id in set(supplier_ids)]
            if not orders:
                return {"error": f"no suppliers match {supplier_ids}"}
        agents = AdkAgents()  # a fresh model-call budget for this run
        run = await run_assessment(
            orders, clock.today(), collector=agents, brief_writer=agents, reference=default_reference(), clock=clock
        )
        path = repo.save(run)
        tool_context.state[SUMMARY_STATE_KEY] = summary_json(run)
        return {
            "run_id": run.run_id,
            "saved_to": str(path),
            "ranking": ranking_table(run.scores),
            "brief_markdown": run.brief_markdown,
            "errors": run.errors,
        }

    def get_ranking() -> dict[str, Any]:
        """Return the ranked supplier table from the most recent saved run (engine scores)."""
        run = repo.latest()
        if run is None:
            return {"error": "no saved runs yet; run a full assessment first"}
        return {"run_id": run.run_id, "as_of": str(run.as_of), "table": ranking_table(run.scores)}

    def get_supplier_breakdown(supplier_id: str) -> dict[str, Any]:
        """Return one supplier's engine scores, area statuses, signals and drivers from the latest run."""
        run = repo.latest()
        if run is None:
            return {"error": "no saved runs yet; run a full assessment first"}
        for s in run.scores:
            if s.supplier_id == supplier_id:
                return {"run_id": run.run_id, **s.model_dump(mode="json")}
        return {"error": f"{supplier_id} not in run {run.run_id}"}

    return [run_full_assessment, get_ranking, get_supplier_breakdown]
