"""The rules lockfile: rule id -> (version, hash of the rule's normalized source).

rules_version hashes rule ids and versions only, so it can't see a rule whose logic changed while
its version didn't. The lockfile closes that gap: a test compares every rule's source hash with
domain/policy/rules.lock.json, and `supplier-risk rules lock` refuses to record a changed rule
whose version wasn't bumped.

The hash covers the rule function's syntax tree, so whitespace, comments, the docstring, the
function's name and its decorator don't count; any change to what the code does does. Helpers
and constants a rule calls (domain/policy/text.py, module-level helpers) are not hashed.
"""

import ast
import hashlib
import inspect
import json
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from supplier_risk.domain.policy import rules
from supplier_risk.domain.policy.rules import (
    QUOTE_NOT_REUSED_IN_RUN,
    QUOTE_NOT_REUSED_IN_RUN_VERSION,
    RECORD_RULES,
    quote_not_reused_in_run,
)

LOCK_PATH = Path(rules.__file__).with_name("rules.lock.json")
LOCK_COMMAND = "supplier-risk rules lock"


@dataclass(frozen=True)
class LockEntry:
    version: int
    source_sha256: str


def current_rules() -> dict[str, tuple[int, Callable[..., Any]]]:
    """Every rule in evaluation order: id -> (version, the function that implements it)."""
    out: dict[str, tuple[int, Callable[..., Any]]] = {r.id: (r.version, r.check) for r in RECORD_RULES}
    out[QUOTE_NOT_REUSED_IN_RUN] = (QUOTE_NOT_REUSED_IN_RUN_VERSION, quote_not_reused_in_run)
    return out


def _canonical(node: Any) -> Any:
    """A syntax tree as plain data. Empty and None fields are skipped so the form is the same on
    every supported Python version; ctx (load/store) and type comments carry no behavior."""
    if isinstance(node, ast.AST):
        fields = {}
        for name in node._fields:
            if name in ("ctx", "type_comment"):
                continue
            value = getattr(node, name, None)
            if value is None or value == []:
                continue
            fields[name] = _canonical(value)
        return [type(node).__name__, fields]
    if isinstance(node, list):
        return [_canonical(x) for x in node]
    return node


def source_hash(fn: Callable[..., Any]) -> str:
    """SHA-256 of the function's normalized source: no whitespace, comments, docstring, name or decorators."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    func = tree.body[0]
    assert isinstance(func, ast.FunctionDef), f"{fn!r} is not a plain function"
    func.decorator_list = []
    func.name = "_"
    first = func.body[0] if func.body else None
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        func.body = func.body[1:]
    canonical = json.dumps(_canonical(func), sort_keys=True, separators=(",", ":"), default=repr)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def current_entries(
    rule_set: dict[str, tuple[int, Callable[..., Any]]] | None = None,
) -> dict[str, LockEntry]:
    rule_set = current_rules() if rule_set is None else rule_set
    return {rule_id: LockEntry(version, source_hash(fn)) for rule_id, (version, fn) in rule_set.items()}


def read_lock(path: Path | None = None) -> dict[str, LockEntry]:
    path = path or LOCK_PATH
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    return {rule_id: LockEntry(e["version"], e["source_sha256"]) for rule_id, e in data["rules"].items()}


def render_lock(entries: dict[str, LockEntry]) -> str:
    data = {
        "generated_by": LOCK_COMMAND,
        "note": "Each rule's version and a hash of its normalized source. Change a rule's logic -> bump its "
        "version in domain/policy/rules.py -> run the command above.",
        "rules": {rid: {"version": e.version, "source_sha256": e.source_sha256} for rid, e in entries.items()},
    }
    return json.dumps(data, indent=2) + "\n"


def unbumped_changes(current: dict[str, LockEntry], locked: dict[str, LockEntry]) -> list[str]:
    """Rules whose source changed while their version didn't go up. These would make rules_version lie."""
    problems = []
    for rule_id, cur in current.items():
        old = locked.get(rule_id)
        if old is None:
            continue
        if cur.version < old.version:
            problems.append(f"{rule_id}: version went down from {old.version} to {cur.version}")
        elif cur.source_sha256 != old.source_sha256 and cur.version == old.version:
            problems.append(
                f"{rule_id}: its source changed but its version is still {cur.version}. "
                f"Bump its version in domain/policy/rules.py, then run `{LOCK_COMMAND}`."
            )
    return problems


def check_lock(current: dict[str, LockEntry], locked: dict[str, LockEntry]) -> list[str]:
    """Everything that makes the lockfile disagree with the code; empty when it is current."""
    problems = unbumped_changes(current, locked)
    for rule_id, cur in current.items():
        old = locked.get(rule_id)
        if old is None:
            problems.append(f"{rule_id}: new rule, not in the lockfile. Run `{LOCK_COMMAND}`.")
        elif cur.version > old.version:
            problems.append(
                f"{rule_id}: version bumped to {cur.version} (lockfile has {old.version}). Run `{LOCK_COMMAND}`."
            )
    for rule_id in sorted(locked.keys() - current.keys()):
        problems.append(f"{rule_id}: in the lockfile but no longer a rule. Run `{LOCK_COMMAND}`.")
    return problems


class LockRefused(Exception):
    """A rule changed without a version bump; the lockfile was left as it was."""


def lock(path: Path | None = None, current: dict[str, LockEntry] | None = None) -> list[str]:
    """Rewrite the lockfile from the code. Refuses (LockRefused) if any rule changed without a bump.
    Returns one line per change it recorded."""
    path = path or LOCK_PATH
    current = current_entries() if current is None else current
    locked = read_lock(path)
    refused = unbumped_changes(current, locked)
    if refused:
        raise LockRefused("\n".join(refused))
    changes = []
    for rule_id, cur in current.items():
        old = locked.get(rule_id)
        if old is None:
            changes.append(f"added {rule_id} v{cur.version}")
        elif old != cur:
            changes.append(f"updated {rule_id} v{old.version} -> v{cur.version}")
    changes += [f"removed {rule_id}" for rule_id in sorted(locked.keys() - current.keys())]
    path.write_text(render_lock(current))
    return changes
