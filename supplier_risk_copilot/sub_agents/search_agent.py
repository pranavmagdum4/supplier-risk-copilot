"""search_agent: google_search only. Wrapped as AgentTool by the evidence agents.

Gemini models before 3.0 can't combine the built-in google_search tool with
function tools in one agent, so search lives here. Its after_model_callback
captures grounding metadata (see tools/grounding.py).
"""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm
from google.adk.tools import AgentTool, google_search

from supplier_risk_copilot.llm import fast_model
from supplier_risk_copilot.tools.grounding import collect_grounding

INSTRUCTION = """\
You are a research assistant with Google Search. Answer the request using search results only.

For each relevant finding, write one bullet, as a single sentence that contains both:
- the date exactly as the source writes it (e.g. "November 28, 2026"), saying whether it is
  the publish date or the date of the event; write "undated" if the result shows no date;
- the fact, stated plainly, with a short phrase taken from the source.
Never fill in today's date or guess a date.

Prefer the most recent sources (last 30 days first). Do not speculate or fill gaps from memory.
If the search finds nothing relevant, reply exactly: NO RELEVANT RESULTS.
Citation ids like [src-1a2b3c] are added to your answer automatically; don't invent them.
"""


def build_search_agent(model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="search_agent",
        model=model or fast_model(),
        description="Searches Google and returns dated findings, each tagged with a [src-xxxxxx] source id.",
        instruction=INSTRUCTION,
        tools=[google_search],
        after_model_callback=collect_grounding,
    )


def build_search_tool(model: BaseLlm | None = None) -> AgentTool:
    return AgentTool(agent=build_search_agent(model))
