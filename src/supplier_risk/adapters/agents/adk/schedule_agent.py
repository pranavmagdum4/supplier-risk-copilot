"""schedule_agent: explains S1-S3 (and L3) from the CSV. No search."""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm

from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model
from supplier_risk.adapters.agents.adk.supplier_tools import supplier_tools
from supplier_risk.application.ports import Clock, SupplierSource

INSTRUCTION = """\
You explain schedule risk for data-center hardware suppliers using the CSV tools only.
S1 (slip days), S2 (float days), S3 (on-time delivery rate) and L3 (qualified alternate supplier)
are derived and scored by the deterministic engine; get them with get_schedule_signals.
Explain what the numbers mean for delivery. Never compute or change a score yourself.
If a field is blank, say the signal is missing; missing never means low risk.
"""


def build_schedule_agent(
    runtime: ModelRuntime, source: SupplierSource, clock: Clock, model: BaseLlm | None = None
) -> LlmAgent:
    return LlmAgent(
        name="schedule_agent",
        model=model or fast_model(runtime),
        description="Explains schedule signals (slip, float, on-time rate) for suppliers from the CSV.",
        instruction=INSTRUCTION,
        tools=supplier_tools(source, clock),
    )
