"""Scripted fake models and helpers for running the workflow through the real ADK Runner, offline."""

import asyncio
import json
import re
from collections.abc import AsyncGenerator, Callable
from datetime import date
from typing import Any

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

from supplier_risk import config
from supplier_risk.adapters.agents.adk.collector import AdkAgents, AgentFactories
from supplier_risk.adapters.agents.adk.geo_tariff_agent import build_geo_tariff_agent
from supplier_risk.adapters.agents.adk.grounding import source_id_for
from supplier_risk.adapters.agents.adk.logistics_agent import build_logistics_agent
from supplier_risk.adapters.agents.adk.reporting_agent import build_reporting_agent
from supplier_risk.adapters.clock import SystemClock
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.adapters.sources.reference_files import load_reference
from supplier_risk.application.assessments import run_assessment
from supplier_risk.application.resume import resume_assessment
from supplier_risk.domain.master import SupplierOrder, po_id_for
from supplier_risk.domain.models import BriefDraft, RiskNarrative, Run

AS_OF = date(2026, 11, 29)
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC123"
SRC = source_id_for(REDIRECT)
REF = load_reference(config.REFERENCE_DIR)


def load_orders() -> list[SupplierOrder]:
    return CsvSupplierSource(config.DATA_CSV).orders()


def orders(*ids: str) -> list[SupplierOrder]:
    return [so for so in load_orders() if so.supplier_id in ids]


def renamed(so: SupplierOrder, supplier_id: str, supplier_name: str | None = None) -> SupplierOrder:
    """The same supplier and PO under another id (so it shares every evidence key with the original)."""
    name = supplier_name or so.supplier.supplier_name
    return so.model_copy(update={
        "supplier": so.supplier.model_copy(update={"supplier_id": supplier_id, "supplier_name": name}),
        "order": so.order.model_copy(update={"supplier_id": supplier_id, "po_id": po_id_for(supplier_id)}),
    })  # fmt: skip


def shared_key_orders() -> list[SupplierOrder]:
    """SUP-001 and a copy of it under another id: same geo key and logistics key."""
    a = orders("SUP-001")[0]
    return [a, renamed(a, "SUP-101", "Twin Supplier")]


# --- Fake models ---------------------------------------------------------------------------------


class Tracker:
    def __init__(self) -> None:
        self.active = 0
        self.peak = 0
        self.calls: list[str] = []


class ScriptedLlm(BaseLlm):
    """Returns whatever `script(request)` builds; sleeps briefly to expose concurrency."""

    model: str = "gemini-fake"
    script: Callable[[LlmRequest], LlmResponse]
    tracker: Tracker | None = None
    label: str = ""

    model_config = {"arbitrary_types_allowed": True}

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        # A call is "active" until its response arrives, not while the caller handles it.
        t = self.tracker
        if t:
            t.calls.append(self.label)
            t.active += 1
            t.peak = max(t.peak, t.active)
        try:
            await asyncio.sleep(0.01)
            response = self.script(llm_request)
        finally:
            if t:
                t.active -= 1
        yield response


def call(name: str, **args: Any) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=name, args=args))])
    )


def text(t: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=t)]))


def last_response(req: LlmRequest) -> types.FunctionResponse | None:
    for content in reversed(req.contents):
        for p in content.parts or []:
            if p.function_response:
                return p.function_response
        if content.role == "user" and any(p.text for p in content.parts or []):
            return None
    return None


SEARCH_LINES = [
    "[published 2026-11-20] Protests in Taipei disrupted the capital, officials said.",
    "[event 2026-11-25] Berthing waits at Kaohsiung and Keelung rose to three days.",
    "[published 2026-11-20] India's duty on HS 851762 rises to 15% effective January 1, 2027.",
    "[published 2026-11-20] Current customs duty on HS 851762 is 5% for imports into India.",
    "[published 2026-11-10] Taiwan added licence rules for optical transceivers on November 10, 2026.",
    "[event 2026-11-25] Keelung port remains severely congested with yard density near 95%.",
]
SEARCH_TEXT = "\n".join(SEARCH_LINES)


def search_script(req: LlmRequest | None) -> LlmResponse:
    t, supports, offset = SEARCH_TEXT, [], 0
    for line in SEARCH_LINES:  # one support per line; the segment skips the [date] prefix like Google's do
        fact_start = offset + len(line.split("] ", 1)[0].encode()) + 2
        end = offset + len(line.encode())
        supports.append(
            types.GroundingSupport(
                segment=types.Segment(start_index=fact_start, end_index=end, text=line.split("] ", 1)[1]),
                grounding_chunk_indices=[0],
            )
        )
        offset = end + 1
    gm = types.GroundingMetadata(
        grounding_chunks=[types.GroundingChunk(web=types.GroundingChunkWeb(uri=REDIRECT, title="reuters.com"))],
        grounding_supports=supports,
    )
    resp = text(t)
    resp.grounding_metadata = gm
    return resp


def prompt(req: LlmRequest) -> str:
    return " ".join(p.text or "" for c in req.contents for p in c.parts or [] if c.role == "user")


def _run_signals(req: LlmRequest) -> set[str]:
    m = re.search(r"Signals for this run: ([A-Z0-9, ]+)\.", prompt(req))
    return {x.strip() for x in m.group(1).split(",")} if m else set()


def _key_name(req: LlmRequest) -> str:
    m = re.search(r"(?:Origin country|Shipping lane|Origin port|HS code): ([^.(]+)", prompt(req))
    return m.group(1).strip() if m else "this key"


def evidence_script(record_args: list[dict[str, Any]]) -> Callable[[LlmRequest], LlmResponse]:
    """search once -> record the items this run covers (citing the src id it saw) -> finish."""

    def script(req: LlmRequest) -> LlmResponse:
        last = last_response(req)
        if last is None:
            return call("search_agent", request="latest news")
        todo = [a for a in record_args if a["signal_id"] in _run_signals(req)]
        if last.name == "search_agent" and todo:
            ids = re.findall(r"src-[0-9a-f]{6}", json.dumps(last.response))
            assert ids, "search results reached the agent without source ids"
            rationale = f"The source describes current conditions for {_key_name(req)}."
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="record_evidence",
                                args={"rationale": rationale, **a, "source": a.get("source", ids[0])},
                            )
                        )
                        for a in todo
                    ],
                )
            )
        return text("Done.")

    return script


def report_script(req: LlmRequest) -> LlmResponse:
    summary = req.config.system_instruction
    summary = summary if isinstance(summary, str) else json.dumps(str(summary))
    ids = re.findall(r'"top_risk_ids": \[([^\]]*)\]', summary)
    top = re.findall(r"SUP-\d{3}", ids[0]) if ids else []
    draft = BriefDraft(
        headline="Two suppliers need attention.",
        top_risks=[
            RiskNarrative(
                supplier_id=s, why_it_matters="Go-live at risk.", mitigation="Expedite.", owner_role="Logistics lead"
            )
            for s in top
        ],
    )
    return text(draft.model_dump_json())


G1_RECORD = {
    "signal_id": "G1",
    "level": "high",
    "evidence_date": "2026-11-20",
    "date_basis": "published",
    "quote": "Protests in Taipei disrupted the capital, officials said.",
}
L1_RECORD = {
    "signal_id": "L1",
    "level": "medium",
    "evidence_date": "2026-11-25",
    "date_basis": "event",
    "quote": "Berthing waits at Kaohsiung and Keelung rose to three days.",
}


def factories(
    tracker: Tracker | None = None,
    geo_records: list[dict[str, Any]] | None = None,
    logi_records: list[dict[str, Any]] | None = None,
) -> AgentFactories:
    """Agent factories whose models are scripted fakes (each factory still receives the run's runtime)."""
    geo = geo_records or [G1_RECORD]
    logi = logi_records or [L1_RECORD]

    def fake(script: Callable[[LlmRequest], LlmResponse], label: str) -> ScriptedLlm:
        return ScriptedLlm(script=script, tracker=tracker, label=label)

    return AgentFactories(
        geo_tariff=lambda rt: build_geo_tariff_agent(
            rt, fake(evidence_script(geo), "geo"), fake(search_script, "search")
        ),
        logistics=lambda rt: build_logistics_agent(
            rt, fake(evidence_script(logi), "logistics"), fake(search_script, "search")
        ),
        reporting=lambda rt: build_reporting_agent(rt, fake(report_script, "report")),
    )


# --- Running use cases with fakes -----------------------------------------------------------------


def assess(rs: list[SupplierOrder], run_id: str, f: AgentFactories | None = None, **kw: Any) -> Run:
    agents = AdkAgents(f or factories())
    return asyncio.run(
        run_assessment(
            rs,
            AS_OF,
            run_id=run_id,
            collector=agents,
            brief_writer=agents,
            reference=REF,
            clock=SystemClock(),
            **kw,
        )
    )


def resume(run: Run, f: AgentFactories | None = None, **kw: Any) -> Run:
    agents = AdkAgents(f or factories())
    return asyncio.run(
        resume_assessment(
            run,
            load_orders(),
            collector=agents,
            brief_writer=agents,
            reference=REF,
            clock=SystemClock(),
            **kw,
        )
    )
