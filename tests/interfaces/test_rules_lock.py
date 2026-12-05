"""The rules lockfile keeps rules_version honest: a rule's logic can't change without a version bump."""

import pytest

from supplier_risk.interfaces.cli import main as cli
from supplier_risk.interfaces.cli import rules_lock
from supplier_risk.interfaces.cli.rules_lock import (
    LOCK_COMMAND,
    LockEntry,
    LockRefused,
    check_lock,
    current_entries,
    lock,
    read_lock,
    source_hash,
)


def test_rules_lockfile_is_current():
    """Fails when a rule's source changed but its version didn't (or the lockfile is stale)."""
    problems = check_lock(current_entries(), read_lock())
    assert not problems, "rules.lock.json disagrees with the rules:\n" + "\n".join(problems)


# --- The source hash ---------------------------------------------------------------------------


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


# --- Checking and locking --------------------------------------------------------------------------------


def _entries(fn, version=1):
    return current_entries({"QUOTE_MAX_WORDS": (version, fn)})


def test_changed_rule_without_a_bump_fails_with_instructions():
    locked = _entries(original)
    problems = check_lock(_entries(changed), locked)
    assert problems == [
        "QUOTE_MAX_WORDS: its source changed but its version is still 1. "
        f"Bump its version in domain/policy/rules.py, then run `{LOCK_COMMAND}`."
    ]
    assert check_lock(_entries(cosmetic), locked) == []


def test_bumped_but_not_relocked_and_new_or_removed_rules_are_reported():
    locked = _entries(original)
    assert (
        "version bumped to 2 (lockfile has 1). Run `supplier-risk rules lock`."
        in check_lock(_entries(changed, version=2), locked)[0]
    )
    assert "new rule" in check_lock(_entries(original), {})[0]
    assert "no longer a rule" in check_lock({}, locked)[0]
    assert "version went down" in check_lock(_entries(original, version=1), _entries(original, version=2))[0]


def test_lock_refuses_an_unbumped_change_and_writes_nothing(tmp_path):
    path = tmp_path / "rules.lock.json"
    assert lock(path, _entries(original)) == ["added QUOTE_MAX_WORDS v1"]
    before = path.read_bytes()
    with pytest.raises(LockRefused, match="Bump its version"):
        lock(path, _entries(changed))
    assert path.read_bytes() == before


def test_lock_records_a_bumped_change(tmp_path):
    path = tmp_path / "rules.lock.json"
    lock(path, _entries(original))
    assert lock(path, _entries(changed, version=2)) == ["updated QUOTE_MAX_WORDS v1 -> v2"]
    assert read_lock(path) == {"QUOTE_MAX_WORDS": LockEntry(2, source_hash(changed))}
    assert lock(path, _entries(changed, version=2)) == []


def test_cli_rules_lock(tmp_path, monkeypatch, capsys):
    path = tmp_path / "rules.lock.json"
    monkeypatch.setattr(rules_lock, "LOCK_PATH", path)
    cli.main(["rules", "lock"])
    assert read_lock(path) == current_entries() and "added SIGNAL_KNOWN v1" in capsys.readouterr().out

    monkeypatch.setattr(rules_lock, "current_entries", lambda: _entries(changed))
    path.write_text(rules_lock.render_lock(_entries(original)))
    with pytest.raises(SystemExit, match="refusing to update the rules lockfile"):
        cli.main(["rules", "lock"])
