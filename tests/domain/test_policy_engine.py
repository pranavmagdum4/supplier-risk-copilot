"""The policy engine itself: rule identity, ordering, verdicts and rules_version."""

import ast
from dataclasses import replace
from pathlib import Path

from supplier_risk.domain.policy import engine, rules
from supplier_risk.domain.policy.context import EvidenceArgs, PolicyContext
from supplier_risk.domain.policy.engine import evaluate, rule_ids, rules_version
from supplier_risk.domain.policy.rules import PASS, RECORD_RULES, Rule, quote_not_reused_in_run, reject
from tests.support.fakes import REF

# Change these deliberately, together with the rule or reference change that moves them.
RULES_VERSION = "9758612bc409"  # M0.1: SHARED_VERSION joined the hash (was f930dc6a809d)
REFERENCE_VERSION = "c39a0b43c1a5"


def test_rule_ids_are_unique_and_upper_snake():
    ids = rule_ids()
    assert len(ids) == len(set(ids)) == 34
    assert all(i.replace("_", "").isalnum() and i == i.upper() for i in ids)
    assert {"T1_VALUE_IN_QUOTE", "DATE_IN_SOURCE_TEXT", "KEY_NAMED_IN_LINE", "LOW_NEEDS_TIER_1_2"} <= set(ids)


def test_versions_are_pinned():
    assert REF.version == REFERENCE_VERSION
    assert rules_version(REF) == RULES_VERSION


def test_rules_version_moves_with_any_rule_or_reference_change(monkeypatch):
    bumped = tuple(replace(r, version=r.version + 1) if r.id == "T1_VALUE_IN_QUOTE" else r for r in RECORD_RULES)
    monkeypatch.setattr(engine, "RECORD_RULES", bumped)
    assert rules_version(REF) != RULES_VERSION
    monkeypatch.setattr(engine, "RECORD_RULES", tuple(reversed(RECORD_RULES)))  # order is behavior
    assert rules_version(REF) != RULES_VERSION
    monkeypatch.setattr(engine, "RECORD_RULES", RECORD_RULES)
    other = REF.model_copy(update={"aliases": REF.aliases.model_copy(update={"ports": {}})})
    assert rules_version(other) != RULES_VERSION
    monkeypatch.setattr(engine, "SHARED_VERSION", engine.SHARED_VERSION + 1)  # shared policy code changed
    assert rules_version(REF) != RULES_VERSION


def test_evaluation_stops_at_the_first_rejection():
    args = EvidenceArgs(signal_id="Z9", source="", quote="", rationale="")  # breaks many rules
    v = evaluate(args, PolicyContext(tiers=REF.tiers))
    assert [r.rule_id for r in v.results] == ["SIGNAL_KNOWN"] and v.record is None
    assert v.rejection is not None and v.reason == "unknown signal_id 'Z9'"


def test_custom_rule_sets_run_in_the_given_order():
    first = Rule("ALWAYS_PASS", 1, lambda c: PASS)
    second = Rule("ALWAYS_REJECT", 1, lambda c: reject("no"))
    v = evaluate(EvidenceArgs("G1", "x", "q", "r"), PolicyContext(tiers=REF.tiers), (first, second))
    assert [r.rule_id for r in v.results] == ["ALWAYS_PASS", "ALWAYS_REJECT"] and v.reason == "no"


def test_quote_reuse_across_the_run():
    used = {"protests disrupted the capital": "G1 for country|Taiwan"}
    assert quote_not_reused_in_run("Protests disrupted the CAPITAL!", used).reason == (
        "quote already used by G1 for country|Taiwan"
    )
    assert quote_not_reused_in_run("Ports reopened", used) == PASS


def test_every_record_rule_is_a_module_level_function_in_rules_py():
    """One rule = one named function: each Rule in RECORD_RULES is defined with @rule in rules.py."""
    tree = ast.parse(Path(rules.__file__).read_text())
    decorated = {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and any(isinstance(d, ast.Call) and getattr(d.func, "id", "") == "rule" for d in node.decorator_list)
    }
    assert {r.check.__name__ for r in RECORD_RULES} == decorated
