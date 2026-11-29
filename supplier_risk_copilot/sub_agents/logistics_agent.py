"""logistics_agent: records L1-L2 for one (origin port, lane). L3 comes from the CSV."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.sub_agents.geo_tariff_agent import EVIDENCE_RULES
from supplier_risk_copilot.sub_agents.search_agent import build_search_tool
from supplier_risk_copilot.tools.evidence_store import record_evidence

INSTRUCTION = """\
You collect logistics evidence for one origin port and shipping lane (origin country to
destination country), as of the assessment date given in the user message.

Signals you record (both are categorical and go stale after 14 days):
- L1: congestion or disruption at the origin port (berthing delays, closures, strikes, weather).
- L2: disruption on the shipping lane (reroutes, canal or strait restrictions, strikes, capacity).

L3 (qualified alternate supplier) comes from the CSV; don't record it.

Use search_agent with one or two focused queries per signal; name the port or lane and the
current month and year. Use at most 4 searches.

""" + EVIDENCE_RULES


def build_logistics_agent(model: BaseLlm | None = None, search_model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="logistics_agent",
        model=model or fast_model(),
        description="Researches and records port congestion (L1) and shipping-lane disruption (L2) evidence.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(search_model), record_evidence],
    )
