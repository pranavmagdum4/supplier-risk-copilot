"""geo_tariff_agent: records G1 (per country), G2 (per country + item) and T1-T2 (per HS code + origin + destination)."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk.adapters.agents.adk.evidence_rules import EVIDENCE_RULES, limit_searches, rubric_text
from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model
from supplier_risk.adapters.agents.adk.record_evidence import record_evidence
from supplier_risk.adapters.agents.adk.search_agent import build_search_tool

INSTRUCTION = (
    """\
You collect geopolitical and tariff evidence for one key. The user message gives the
assessment date, the key (an origin country, a country and item category, or an HS code with
origin and destination) and the signals this run covers. Record only those signals.

Signals:
- G1 (key: origin country): political stability or unrest in the origin country (stale after 30 days).
- G2 (key: origin country + item category): export-control or sanctions exposure for this item
  category from this origin (90 days).
- T1 (key: HS code + origin + destination): the customs duty rate in percent the destination
  applies to this exact HS code from this origin (90 days).
- T2 (same key as T1): an announced or pending tariff change (30 days).

T1 rules (quoted, never calculated):
- value must be a rate written in the quote, e.g. quote "attracts 20% BCD" -> value 20.
- Customs duty only: exclude VAT, GST and IGST. Never add rates together or compute a landed
  or effective rate; record what the source states.
- If the source gives a range across sub-codes (e.g. "0% for some items, 20% for others"),
  record the highest duty rate with value_basis="range_max"; otherwise value_basis="exact".
- T2: a publish date and an effective date are different. An article published 2026-11-18
  saying a duty applies from 2027-01-01 means evidence_date=2026-11-18, date_basis=published,
  effective_date=2027-01-01.

Level rubric:
"""
    + rubric_text(["G1", "G2", "T2"])
    + """

Use search_agent with one or two focused queries per signal; name the country, item or HS code
and the current month and year. Use search_agent at most 2 times per signal.

"""
    + EVIDENCE_RULES
)


def build_geo_tariff_agent(
    runtime: ModelRuntime, model: BaseLlm | None = None, search_model: BaseLlm | None = None
) -> LlmAgent:
    return LlmAgent(
        name="geo_tariff_agent",
        model=model or fast_model(runtime),
        description="Researches and records origin-country stability (G1), export-control exposure (G2) "
        "and tariff (T1-T2) evidence.",
        instruction=INSTRUCTION,
        tools=[build_search_tool(runtime, search_model), record_evidence],
        before_tool_callback=limit_searches,
    )
