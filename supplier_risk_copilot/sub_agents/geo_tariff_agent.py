"""geo_tariff_agent: records G1 (per country), G2 (per country + item) and T1-T2 (per HS code + origin + destination)."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.sub_agents.search_agent import build_search_tool
from supplier_risk_copilot.tools.evidence_store import record_evidence

EVIDENCE_RULES = """\
How to record:
- Call record_evidence once per signal you can support, with: signal_id; level (low, medium,
  high or severe) or, for T1 only, value; source = the [src-xxxxxx] id printed next to the fact;
  evidence_date = that source's publish date (YYYY-MM-DD); quote = 25 words or fewer from it;
  effective_date = when the change takes or took effect, if the source says so.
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
You collect geopolitical and tariff evidence for one key. The user message gives the
assessment date, the key (an origin country, a country and item category, or an HS code with
origin and destination) and the signals this run covers. Record only those signals.

Signals:
- G1 (key: origin country): political stability or unrest in the origin country (stale after 30 days).
- G2 (key: origin country + item category): export-control or sanctions exposure for this item
  category from this origin (90 days).
- T1 (key: HS code + origin + destination): the current tariff rate in percent the destination
  applies to this HS code from this origin, including additional duties in force (90 days).
  Record it as value, e.g. 25.
- T2 (same key as T1): an announced or pending tariff change (30 days).

Two different dates:
- evidence_date is the day the source was published. Always required; it decides staleness.
- effective_date is the day a change takes or took effect (it may be in the future). When the
  source gives both, record both. For T2, pass effective_date whenever the source states one.
  Example: an article published 2026-11-18 saying a duty applies from 2027-01-01 means
  evidence_date=2026-11-18 and effective_date=2027-01-01.

Use search_agent with one or two focused queries per signal; name the country, item or HS code
and the current month and year. Use at most 4 searches.

""" + EVIDENCE_RULES


def build_geo_tariff_agent(model: BaseLlm | None = None, search_model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="geo_tariff_agent",
        model=model or fast_model(),
        description="Researches and records origin-country stability (G1), export-control exposure (G2) "
                    "and tariff (T1-T2) evidence.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(search_model), record_evidence],
    )
