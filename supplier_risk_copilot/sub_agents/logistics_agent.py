"""logistics_agent: records G3 + L2 (per lane) and L1 (per origin port). L3 comes from the CSV."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.sub_agents.geo_tariff_agent import EVIDENCE_RULES
from supplier_risk_copilot.sub_agents.search_agent import build_search_tool
from supplier_risk_copilot.tools.evidence_store import record_evidence

INSTRUCTION = """\
You collect route and port evidence for one key. The user message gives the assessment date,
the key (a shipping lane from origin country to destination country, or an origin port) and
the signals this run covers. Record only those signals.

Signals:
- G3 (key: lane): conflict or chokepoint exposure on the route, e.g. straits, canals or
  contested waters it passes (stale after 30 days).
- L2 (key: lane): shipping-lane disruption such as reroutes, canal or strait restrictions,
  strikes or capacity cuts (14 days).
- L1 (key: origin port): congestion or disruption at the port, e.g. berthing delays,
  closures, strikes or weather (14 days).

L3 (qualified alternate supplier) comes from the CSV; don't record it.

Use search_agent with one or two focused queries per signal; name the lane or port and the
current month and year. Use at most 4 searches.

""" + EVIDENCE_RULES


def build_logistics_agent(model: BaseLlm | None = None, search_model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="logistics_agent",
        model=model or fast_model(),
        description="Researches and records route chokepoint exposure (G3), lane disruption (L2) "
                    "and origin-port congestion (L1) evidence.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(search_model), record_evidence],
    )
