"""root_agent for adk web. It answers questions and triggers the deterministic workflow."""

from datetime import date

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from supplier_risk_copilot.brief import ranking_table, summary_json
from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.sub_agents.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk_copilot.sub_agents.logistics_agent import build_logistics_agent
from supplier_risk_copilot.sub_agents.reporting_agent import SUMMARY_STATE_KEY, build_reporting_agent
from supplier_risk_copilot.sub_agents.schedule_agent import build_schedule_agent
from supplier_risk_copilot.tools.evidence_store import save_run
from supplier_risk_copilot.tools.scoring_tool import get_ranking, get_supplier_breakdown
from supplier_risk_copilot.tools.supplier_data import list_suppliers, load_rows


async def run_full_assessment(tool_context: ToolContext, supplier_ids: list[str] | None = None) -> dict:
    """Run the full supplier risk assessment: search evidence, engine scores, executive brief.

    This is a fixed Python workflow and takes several minutes. It saves runs/<run_id>.json.

    Args:
      supplier_ids: Optional list of supplier ids to assess, e.g. ["SUP-002"]. Omit for all suppliers.
    """
    from supplier_risk_copilot.workflow import run_assessment  # avoid import cycle at load time

    rows = load_rows()
    if supplier_ids:
        rows = [r for r in rows if r["supplier_id"] in set(supplier_ids)]
        if not rows:
            return {"error": f"no suppliers match {supplier_ids}"}
    run = await run_assessment(rows, date.today(), progress=lambda _: None)
    path = save_run(run)
    tool_context.state[SUMMARY_STATE_KEY] = summary_json(run)
    return {"run_id": run.run_id, "saved_to": str(path), "ranking": ranking_table(run.scores),
            "brief_markdown": run.brief_markdown, "errors": run.errors}


INSTRUCTION = """\
You coordinate a supplier delivery-risk copilot for data-center hardware.

- "Assess all suppliers", "run a full review" or an assessment of specific suppliers: call
  run_full_assessment (pass supplier_ids for a subset). Then show its ranking and brief_markdown
  exactly as returned.
- Questions about the current ranking or one supplier's score: use get_ranking or
  get_supplier_breakdown. Quote engine numbers exactly; never compute or adjust a score.
- Schedule questions (slip, float, on-time rate): transfer to schedule_agent.
- Ad-hoc research on origin-country stability, export controls or tariffs: transfer to
  geo_tariff_agent. Port, shipping-lane or route chokepoint research: transfer to logistics_agent. Rewriting the brief narrative: transfer to reporting_agent.
- Missing data never means low risk; say when a signal or area is missing.
"""

root_agent = LlmAgent(
    name="supplier_risk_coordinator",
    model=fast_model(),
    description="Answers supplier delivery-risk questions and triggers the full assessment workflow.",
    instruction=INSTRUCTION,
    tools=[run_full_assessment, get_ranking, get_supplier_breakdown, list_suppliers],
    sub_agents=[build_schedule_agent(), build_geo_tariff_agent(), build_logistics_agent(),
                build_reporting_agent()],
)
