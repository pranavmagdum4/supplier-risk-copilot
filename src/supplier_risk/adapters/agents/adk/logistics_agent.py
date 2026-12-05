"""logistics_agent: records G3 + L2 (per lane) and L1 (per origin port). L3 comes from the CSV."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk.adapters.agents.adk.evidence_rules import EVIDENCE_RULES, limit_searches, rubric_text
from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model
from supplier_risk.adapters.agents.adk.record_evidence import record_evidence
from supplier_risk.adapters.agents.adk.search_agent import build_search_tool

INSTRUCTION = (
    """\
You collect route and port evidence for one key. The user message gives the assessment date,
the key (a shipping lane from origin country to destination country, or an origin port) and
the signals this run covers. Record only those signals.

Signals:
- G3 (key: lane): conflict or chokepoint exposure on this route now (stale after 30 days).
- L2 (key: lane): disruption to sailings on this lane now (14 days).
- L1 (key: origin port): congestion or disruption at this port now (14 days).

L3 (qualified alternate supplier) comes from the CSV; don't record it.

Level rubric:
"""
    + rubric_text(["G3", "L2", "L1"])
    + """

Use search_agent with one or two focused queries per signal; name the lane or port and the
current month and year. Use search_agent at most 2 times per signal.

"""
    + EVIDENCE_RULES
)


def build_logistics_agent(
    runtime: ModelRuntime, model: BaseLlm | None = None, search_model: BaseLlm | None = None
) -> LlmAgent:
    return LlmAgent(
        name="logistics_agent",
        model=model or fast_model(runtime),
        description="Researches and records route chokepoint exposure (G3), lane disruption (L2) "
        "and origin-port congestion (L1) evidence.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(runtime, search_model), record_evidence],
        before_tool_callback=limit_searches,
    )
