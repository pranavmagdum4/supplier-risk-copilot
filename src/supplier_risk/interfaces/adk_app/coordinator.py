"""root_agent for adk web. It answers questions and triggers the deterministic workflow."""

from google.adk.agents import LlmAgent

from supplier_risk import config
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model
from supplier_risk.adapters.agents.adk.reporting_agent import build_reporting_agent
from supplier_risk.adapters.agents.adk.schedule_agent import build_schedule_agent
from supplier_risk.adapters.agents.adk.supplier_tools import supplier_tools
from supplier_risk.adapters.clock import SystemClock
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.application.master_data import StoredSuppliers
from supplier_risk.interfaces.adk_app.tools import coordinator_tools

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


def build_root_agent() -> LlmAgent:
    """The chat coordinator and its sub-agents, sharing one model runtime for the chat session.
    A full assessment it triggers gets its own runtime (see tools.run_full_assessment)."""
    default_reference()  # load and validate reference data at startup
    runtime = ModelRuntime()
    clock = SystemClock()

    def new_uow() -> SqlUnitOfWork:
        return SqlUnitOfWork(config.DATABASE_URL)  # read per call: the database may be repointed

    source = StoredSuppliers(new_uow)
    run_full_assessment, get_ranking, get_supplier_breakdown = coordinator_tools(new_uow, clock)
    list_suppliers = supplier_tools(source, clock)[0]
    return LlmAgent(
        name="supplier_risk_coordinator",
        model=fast_model(runtime),
        description="Answers supplier delivery-risk questions and triggers the full assessment workflow.",
        instruction=INSTRUCTION,
        tools=[run_full_assessment, get_ranking, get_supplier_breakdown, list_suppliers],
        sub_agents=[
            build_schedule_agent(runtime, source, clock),
            build_geo_tariff_agent(runtime),
            build_logistics_agent(runtime),
            build_reporting_agent(runtime),
        ],
    )
