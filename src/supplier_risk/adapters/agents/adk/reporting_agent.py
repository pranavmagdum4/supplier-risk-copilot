"""reporting_agent (MODEL_REPORT, falls back to MODEL_FAST): narrative for the executive brief.

It returns a structured BriefDraft. Scores, bands, drivers and data gaps are rendered
from the engine next to its prose (see supplier_risk/domain/brief.py), so the
engine always wins.
"""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk.domain.models import BriefDraft
from supplier_risk.adapters.agents.adk.models import ModelRuntime, report_model

SUMMARY_STATE_KEY = "scored_run_summary"
DRAFT_STATE_KEY = "brief_draft"

INSTRUCTION = """\
You write the narrative for an executive brief on data-center hardware delivery risk.
A deterministic engine has already computed every score, band and driver. They are printed
next to your text, so you must not restate or change them.

Rules:
- Write top_risks for exactly the suppliers in top_risk_ids, in that order.
- Never write a numeric score or a band name (Low, Medium, High, Critical). Refer to the facts
  in the drivers instead, e.g. "the ETA is 5 days after the required-on-site date".
- why_it_matters: 1-2 sentences on the impact on the destination data center (go-live, PO value).
- mitigation: one concrete action that addresses the top driver's actual metric. If the top
  driver is float (S2), act on the float shortfall (days the ETA is past the required-on-site
  date), not on the slip versus the original promise. Never propose recovering more time than is
  physically possible, e.g. don't promise to recover a 35-day slip when the shipment is weeks out;
  say what can realistically be gained (expediting, partial shipments, re-sequencing installation).
- owner_role: one role, e.g. Supplier quality manager, Logistics lead, Trade compliance lead,
  Category manager, Data-center program manager.
- A driver with area_scored=false is a known risk in an area that lacks data; you may call it
  a known risk that is not yet in the score.
- headline: one sentence on the portfolio; the only numbers allowed are counts of suppliers.

Scored run (JSON):
{scored_run_summary?}
"""


def build_reporting_agent(runtime: ModelRuntime, model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="reporting_agent",
        model=model or report_model(runtime),
        description="Writes the executive brief narrative (top 3 risks, mitigation, owner) for the latest scored run.",
        instruction=INSTRUCTION,
        output_schema=BriefDraft,
        output_key=DRAFT_STATE_KEY,
    )
