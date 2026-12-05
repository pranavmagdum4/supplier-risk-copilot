"""Agent instructions carry the rubric, anchors and counter-examples from the domain."""

from supplier_risk.adapters.agents.adk.geo_tariff_agent import INSTRUCTION as GEO
from supplier_risk.adapters.agents.adk.logistics_agent import INSTRUCTION as LOGI
from supplier_risk.adapters.agents.adk.reporting_agent import INSTRUCTION as REPORT
from supplier_risk.adapters.agents.adk.search_agent import INSTRUCTION as SEARCH
from supplier_risk.domain.signals import CATALOG, LEVEL_ANCHORS, RUBRICS


def test_every_categorical_signal_has_a_four_level_rubric_in_the_instructions():
    categorical = {s.id for s in CATALOG if s.kind == "categorical"}
    assert set(RUBRICS) == categorical
    for sid in categorical:
        assert list(RUBRICS[sid]) == ["low", "medium", "high", "severe"]
        text = GEO if sid in ("G1", "G2", "T2") else LOGI
        assert all(desc in text for desc in RUBRICS[sid].values())
    for text in (GEO, LOGI):
        assert "handling approximately 25% of global trade" in text  # G3 counter-example
        assert "forced vessels onto longer journeys" in text  # L2 counter-example
        assert "Generic background means don't record the signal" in text


def test_search_agent_prefers_official_sources():
    assert "Prefer official sources" in SEARCH and "port" in SEARCH and "customs" in SEARCH


def test_anchor_phrases_in_signals_and_instructions():
    assert {"severely congested", "suspended", "closed"} <= set(LEVEL_ANCHORS["high"])
    assert {"moderate", "rising"} <= set(LEVEL_ANCHORS["medium"])
    assert {"normal", "no delays", "unchanged"} <= set(LEVEL_ANCHORS["low"])
    assert "'severely congested'" in LOGI and "-> high or severe" in LOGI


def test_reporting_instruction_mitigation_rules():
    assert "top driver's actual metric" in REPORT and "float shortfall" in REPORT
    assert "physically possible" in REPORT
