"""search_agent: google_search only. Wrapped as AgentTool by the evidence agents.

Gemini models before 3.0 can't combine the built-in google_search tool with
function tools in one agent, so search lives here. Its after_model_callback
captures grounding metadata (see grounding.py).
"""

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm
from google.adk.tools import AgentTool, google_search

from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model
from supplier_risk.adapters.agents.adk.grounding import collect_grounding

INSTRUCTION = """\
You are a research assistant with Google Search. Answer the request using search results only.

Prefer official sources: customs and tariff portals, trade and commerce ministries, port
authorities and government advisories. Next best are established news and trade press
(e.g. Reuters, Nikkei Asia, Lloyd's List, JOC, The Loadstar, Drewry, Xeneta, Freightos).
Use other sites only when those have nothing.

For each relevant finding, write one bullet on one line:
- Start with a bracketed date label: [published YYYY-MM-DD] for the page's publish or last-update
  date, [event YYYY-MM-DD] for the date of the event described, or [undated] if the result shows
  no date. For a law or tariff schedule, the date the law was enacted or takes effect is an
  [event …] date, not a publish date.
- Then the fact in the source's own words. Name the country, port, route, item or HS code it is
  about. Keep dates, labels and your own notes out of the fact.
Example: [event 2026-11-25] Keelung port reported low congestion and normal berthing times.
Never fill in today's date or guess a date.

Prefer the most recent sources (last 30 days first). Do not speculate or fill gaps from memory.
If the search finds nothing relevant, reply exactly: NO RELEVANT RESULTS.
Citation ids like [src-1a2b3c] are added to your answer automatically; don't invent them.
"""


def build_search_agent(runtime: ModelRuntime, model: BaseLlm | None = None) -> LlmAgent:
    return LlmAgent(
        name="search_agent",
        model=model or fast_model(runtime),
        description="Searches Google and returns dated findings, each tagged with a [src-xxxxxx] source id.",
        instruction=INSTRUCTION,
        tools=[google_search],
        after_model_callback=collect_grounding,
    )


def build_search_tool(runtime: ModelRuntime, model: BaseLlm | None = None) -> AgentTool:
    return AgentTool(agent=build_search_agent(runtime, model))
