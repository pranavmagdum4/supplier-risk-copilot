"""The rules lockfile keeps rules_version honest: no rule or shared policy code changes without a version bump."""

import inspect

import pytest

from supplier_risk.domain import sources
from supplier_risk.domain.policy import rules, text
from supplier_risk.interfaces.cli import main as cli
from supplier_risk.interfaces.cli import rules_lock
from supplier_risk.interfaces.cli.rules_lock import (
    IMPORTED_CONSTANTS,
    LOCK_COMMAND,
    RULES_PY_SHARED,
    Lock,
    LockEntry,
    LockRefused,
    SharedEntry,
    check_lock,
    constants_hash,
    current_entries,
    current_lock,
    imported_callables,
    imported_constants,
    lock,
    module_hash,
    read_lock,
    rules_shared_hash,
    source_hash,
)


def test_rules_lockfile_is_current():
    """Fails when a rule's source or shared policy code changed without a version bump (or the lockfile is stale)."""
    problems = check_lock(current_lock(), read_lock())
    assert not problems, "rules.lock.json disagrees with the policy code:\n" + "\n".join(problems)


def test_lockfile_covers_shared_policy_code():
    shared = read_lock().shared
    assert shared is not None and shared.version == rules.SHARED_VERSION
    assert set(shared.sources) == {
        "domain/policy/text.py",
        "domain/policy/context.py",
        "domain/policy/engine.py",
        RULES_PY_SHARED,
        IMPORTED_CONSTANTS,
    }


# --- Rule hashes ----------------------------------------------------------------------------------


def original(c):
    return c.quote.split()


def cosmetic(  c  ):  # fmt: skip
    """A docstring and a comment don't count; neither do the name or the layout."""
    # comment

    return c.quote.split(   )  # fmt: skip


def changed(c):
    return c.quote.split(" ")


def test_hash_ignores_whitespace_comments_docstring_and_name():
    assert source_hash(cosmetic) == source_hash(original)


def test_hash_sees_any_change_in_logic():
    assert source_hash(changed) != source_hash(original)


# --- Shared code hashes, on the real sources --------------------------------------------------------

RULES_PY = inspect.getsource(rules)
TEXT_PY = inspect.getsource(text)


def _edit(source: str, old: str, new: str) -> str:
    assert old in source, old
    return source.replace(old, new)


@pytest.mark.parametrize(
    "old, new",
    [
        ("MAX_RATIONALE_WORDS = 40", "MAX_RATIONALE_WORDS = 41"),  # a constant rules read
        ("return round(float(c.args.value), 4)", "return round(float(c.args.value), 3)"),  # helper _t1_value
        ('LANE_SIGNALS = {"G3", "L2"}', 'LANE_SIGNALS = {"G3"}'),
        ('PASS = Outcome("pass")', 'PASS = Outcome("warn")'),  # rule machinery
    ],
)
def test_shared_rules_code_changes_are_seen(old, new):
    assert rules_shared_hash(_edit(RULES_PY, old, new)) != rules_shared_hash(RULES_PY)


def test_rule_bodies_versions_and_comments_are_not_shared_code():
    base = rules_shared_hash(RULES_PY)
    rule_body = _edit(RULES_PY, "if words <= MAX_QUOTE_WORDS else", "if words < MAX_QUOTE_WORDS else")
    assert rules_shared_hash(rule_body) == base  # covered by the rule's own hash instead
    run_rule = _edit(RULES_PY, "first = used.get(normalize_quote(quote))", "first = used.get(quote)")
    assert rules_shared_hash(run_rule) == base
    assert rules_shared_hash(_edit(RULES_PY, "SHARED_VERSION = 1", "SHARED_VERSION = 2")) == base
    assert rules_shared_hash(_edit(RULES_PY, "MAX_RATIONALE_WORDS = 40", "MAX_RATIONALE_WORDS = 40  # note")) == base


def test_text_py_changes_are_seen_but_comments_are_not():
    base = module_hash(TEXT_PY)
    assert module_hash(TEXT_PY + "\n# a comment\n") == base
    assert module_hash(_edit(TEXT_PY, 'r"[^a-z0-9%]+"', 'r"[^a-z0-9%.]+"')) != base


# --- Constants imported from outside domain/policy ----------------------------------------------------


def test_imported_constants_are_found_from_import_statements():
    assert imported_constants() == {
        "supplier_risk.domain.models.MAX_QUOTE_WORDS": 25,
        "supplier_risk.domain.signals.HIGH_SEVERITY_PHRASES": rules.HIGH_SEVERITY_PHRASES,
        "supplier_risk.domain.signals.LEVEL_SCORES": {"low": 10, "medium": 40, "high": 70, "severe": 90},
        "supplier_risk.domain.sources.LOW_MAX_TIER": 2,
    }
    # Functions and classes are reported, not hashed (ADR 0002 lists them).
    assert {"supplier_risk.domain.signals.signal_def", "supplier_risk.domain.sources.source_tier"} <= set(
        imported_callables()
    )


def test_a_new_import_is_covered_automatically():
    source = RULES_PY + "\nfrom supplier_risk.domain.signals import AREA_WEIGHTS\n"
    assert "supplier_risk.domain.signals.AREA_WEIGHTS" in imported_constants([source])


def test_constants_hash_is_canonical():
    assert constants_hash({"a": {"x": 1, "y": 2}}) == constants_hash({"a": {"y": 2, "x": 1}})
    assert constants_hash({"a": (1, 2)}) != constants_hash({"a": [1, 2]})
    assert constants_hash({"a": 1}) != constants_hash({"a": True})
    with pytest.raises(TypeError, match="no canonical form"):
        constants_hash({"a": object()})


def test_changing_low_max_tier_without_a_bump_fails_the_lockfile_check(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "LOW_MAX_TIER", 3)
    assert check_lock(current_lock(), read_lock()) == [
        "shared policy code changed (imported constants) but SHARED_VERSION is still "
        f"{rules.SHARED_VERSION}. Bump SHARED_VERSION in domain/policy/rules.py, then run `{LOCK_COMMAND}`."
    ]
    path = tmp_path / "rules.lock.json"
    path.write_text(rules_lock.LOCK_PATH.read_text())
    with pytest.raises(LockRefused, match="imported constants"):
        lock(path)


# --- Checking and locking --------------------------------------------------------------------------------


def _lock(fn=original, version=1, shared_version=1, shared_hash="aaa") -> Lock:
    return Lock(
        SharedEntry(shared_version, {"domain/policy/text.py": shared_hash}),
        current_entries({"QUOTE_MAX_WORDS": (version, fn)}),
    )


def test_changed_rule_without_a_bump_fails_with_instructions():
    locked = _lock()
    assert check_lock(_lock(changed), locked) == [
        "QUOTE_MAX_WORDS: its source changed but its version is still 1. "
        f"Bump its version in domain/policy/rules.py, then run `{LOCK_COMMAND}`."
    ]
    assert check_lock(_lock(cosmetic), locked) == []


def test_changed_shared_code_without_a_bump_fails_with_instructions():
    assert check_lock(_lock(shared_hash="bbb"), _lock()) == [
        "shared policy code changed (domain/policy/text.py) but SHARED_VERSION is still 1. "
        f"Bump SHARED_VERSION in domain/policy/rules.py, then run `{LOCK_COMMAND}`."
    ]


def test_stale_lockfiles_are_reported():
    locked = _lock()
    assert "version bumped to 2 (lockfile has 1)" in check_lock(_lock(changed, version=2), locked)[0]
    bumped = check_lock(_lock(shared_version=2, shared_hash="b"), locked)
    assert "SHARED_VERSION bumped to 2 (lockfile has 1)" in bumped[0]
    assert "new rule" in check_lock(_lock(), Lock(locked.shared, {}))[0]
    assert "no longer a rule" in check_lock(Lock(locked.shared, {}), locked)[0]
    assert "shared policy code is not in the lockfile" in check_lock(locked, Lock(None, locked.rules))[0]
    assert "version went down" in check_lock(_lock(version=1), _lock(version=2))[0]
    assert "SHARED_VERSION went down" in check_lock(_lock(shared_version=1), _lock(shared_version=2))[0]


def test_lock_refuses_unbumped_changes_and_writes_nothing(tmp_path):
    path = tmp_path / "rules.lock.json"
    assert lock(path, _lock()) == ["added shared v1", "added QUOTE_MAX_WORDS v1"]
    before = path.read_bytes()
    with pytest.raises(LockRefused, match="Bump its version"):
        lock(path, _lock(changed))
    with pytest.raises(LockRefused, match="Bump SHARED_VERSION"):
        lock(path, _lock(shared_hash="bbb"))
    assert path.read_bytes() == before


def test_lock_records_bumped_changes(tmp_path):
    path = tmp_path / "rules.lock.json"
    lock(path, _lock())
    bumped = _lock(changed, version=2, shared_version=2, shared_hash="bbb")
    assert lock(path, bumped) == ["updated shared v1 -> v2", "updated QUOTE_MAX_WORDS v1 -> v2"]
    assert read_lock(path) == Lock(
        SharedEntry(2, {"domain/policy/text.py": "bbb"}), {"QUOTE_MAX_WORDS": LockEntry(2, source_hash(changed))}
    )
    assert lock(path, bumped) == []


def test_cli_rules_lock(tmp_path, monkeypatch, capsys):
    path = tmp_path / "rules.lock.json"
    monkeypatch.setattr(rules_lock, "LOCK_PATH", path)
    cli.main(["rules", "lock"])
    assert read_lock(path) == current_lock()
    assert "added shared v1" in capsys.readouterr().out

    monkeypatch.setattr(rules_lock, "current_lock", lambda: _lock(shared_hash="bbb"))
    path.write_text(rules_lock.render_lock(_lock()))
    with pytest.raises(SystemExit, match="Bump SHARED_VERSION"):
        cli.main(["rules", "lock"])
