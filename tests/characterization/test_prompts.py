"""Prompts are behavior: every agent instruction and tool declaration the model sees, pinned byte for byte.

tests/fixtures/prompts.json was generated from the pre-M0 code (main at b7e798f).
"""

import json
from pathlib import Path

from google.adk.tools import FunctionTool

from supplier_risk import config
from supplier_risk.adapters.agents.adk import (
    geo_tariff_agent,
    logistics_agent,
    reporting_agent,
    schedule_agent,
    search_agent,
)
from supplier_risk.adapters.agents.adk.record_evidence import record_evidence
from supplier_risk.adapters.agents.adk.supplier_tools import supplier_tools
from supplier_risk.adapters.clock import SystemClock
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.interfaces.adk_app import coordinator
from supplier_risk.interfaces.adk_app.tools import coordinator_tools

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "prompts.json"


def current() -> str:
    source, clock = CsvSupplierSource(config.DATA_CSV), SystemClock()
    tools = [
        record_evidence,
        *coordinator_tools(FileRunRepository(config.RUNS_DIR), source, clock),
        *supplier_tools(source, clock),
    ]
    out = {
        "instructions": {
            "supplier_risk_coordinator": coordinator.INSTRUCTION,
            "geo_tariff_agent": geo_tariff_agent.INSTRUCTION,
            "logistics_agent": logistics_agent.INSTRUCTION,
            "search_agent": search_agent.INSTRUCTION,
            "reporting_agent": reporting_agent.INSTRUCTION,
            "schedule_agent": schedule_agent.INSTRUCTION,
        },
        "tools": {
            f.__name__: FunctionTool(f)._get_declaration().model_dump(mode="json", exclude_none=True) for f in tools
        },
    }
    return json.dumps(out, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def test_prompts_and_tool_declarations_are_unchanged():
    assert current().encode("utf-8") == FIXTURE.read_bytes()
