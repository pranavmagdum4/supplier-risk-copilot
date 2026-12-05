"""The adk web entrypoint loads through ADK's own agent loader, without calling a model."""

from pathlib import Path

from google.adk.cli.utils.agent_loader import AgentLoader

import supplier_risk.interfaces.adk_app as adk_app

AGENTS_DIR = str(Path(adk_app.__file__).parent)


def test_adk_web_lists_and_loads_the_app():
    loader = AgentLoader(AGENTS_DIR)
    assert loader.list_agents() == ["supplier_risk_copilot"]
    root = loader.load_agent("supplier_risk_copilot")
    assert root.name == "supplier_risk_coordinator"
    assert [a.name for a in root.sub_agents] == ["schedule_agent", "geo_tariff_agent", "logistics_agent",
                                                 "reporting_agent"]  # fmt: skip
    tools = {getattr(t, "__name__", getattr(t, "name", "")) for t in root.tools}
    assert tools == {"run_full_assessment", "get_ranking", "get_supplier_breakdown", "list_suppliers"}
    schedule = root.sub_agents[0]
    assert {t.__name__ for t in schedule.tools} == {"list_suppliers", "get_supplier", "get_schedule_signals"}


def test_chat_agents_share_one_runtime():
    loader = AgentLoader(AGENTS_DIR)
    root = loader.load_agent("supplier_risk_copilot")
    runtimes = {id(a.model.runtime) for a in [root, *root.sub_agents]}
    assert len(runtimes) == 1
