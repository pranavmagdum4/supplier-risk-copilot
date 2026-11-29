"""geo_tariff_agent: records G1-G3 and T1-T2 for one (origin country, HS code, destination)."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.sub_agents.search_agent import build_search_tool
from supplier_risk_copilot.tools.evidence_store import record_evidence

EVIDENCE_RULES = """\
How to record:
- Call record_evidence once per signal you can support, with: signal_id; level (low, medium,
  high or severe) or, for T1 only, value; source = the [src-xxxxxx] id printed next to the fact;
  evidence_date = that source's publish date (YYYY-MM-DD); quote = 25 words or fewer from it.
- Levels: low = a dated source says current conditions are stable or normal; medium = tension
  or restrictions that could plausibly delay deliveries; high = active disruption, new
  restrictions or escalation likely to delay or add cost; severe = conflict, embargo, closure
  or a ban that directly hits this item or route.
- "No news found" is never low. Record low only when a dated source describes the current
  state. If you can't find a dated, relevant source, don't record the signal; it stays missing.
- If record_evidence returns an error, fix the argument and retry. If you still can't satisfy
  it, skip the signal.
- Prefer the newest sources. You never compute scores; the engine does.
- Finish with one line per signal: recorded (level or value, source domain, date) or missing (why).
"""

INSTRUCTION = """\
You collect evidence for geopolitical and tariff delivery risk for one sourcing key: origin
country, item category and HS code, destination country, and an assessment date (given in
the user message).

Signals you record:
- G1: political stability or unrest in the origin country (goes stale after 30 days).
- G2: export-control or sanctions exposure for this item category from origin to destination (90 days).
- G3: conflict or chokepoint exposure on the shipping route from origin to destination (30 days).
- T1: the current tariff rate in percent the destination applies to this HS code from this
  origin, including any additional duties in force (90 days). Record it as value, e.g. 25.
- T2: an announced or pending tariff change with an effective date for this HS code, origin
  and destination (30 days).

Use search_agent with one focused query per signal; name the country, item, HS code and the
current month and year. Use at most 6 searches.

""" + EVIDENCE_RULES


def build_geo_tariff_agent(model: BaseLlm | None = None, search_model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="geo_tariff_agent",
        model=model or fast_model(),
        description="Researches and records geopolitical (G1-G3) and tariff (T1-T2) evidence "
                    "for an origin country, HS code and destination.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(search_model), record_evidence],
    )
