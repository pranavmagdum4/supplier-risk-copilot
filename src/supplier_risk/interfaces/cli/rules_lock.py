"""The rules lockfile: what rules_version claims, checked against the code.

rules_version hashes rule ids and versions and SHARED_VERSION, so it can't see code that changed
while its version didn't. domain/policy/rules.lock.json closes that gap. It records:

- per rule: its version and a hash of the rule function's normalized source;
- shared: SHARED_VERSION and a hash of each piece of policy code the rules share (text.py,
  context.py, engine.py, and everything in rules.py that isn't a rule, a rule list or a version),
  plus "imported constants": the values of every constant the policy modules import from outside
  domain/policy (e.g. LOW_MAX_TIER, LEVEL_SCORES), found from their import statements.

A test compares the lockfile with the code, and `supplier-risk rules lock` refuses to record a
change whose version (the rule's, or SHARED_VERSION) wasn't bumped.

Hashes cover syntax trees, so whitespace, comments and docstrings don't count (nor, for a rule,
its function name and decorator); any change to what the code does does. Functions and classes
imported from outside domain/policy are not hashed: see imported_callables().
"""

import ast
import hashlib
import importlib
import inspect
import json
import re
import textwrap
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from supplier_risk.domain.policy import context, engine, rules, text
from supplier_risk.domain.policy.rules import (
    QUOTE_NOT_REUSED_IN_RUN,
    QUOTE_NOT_REUSED_IN_RUN_VERSION,
    RECORD_RULES,
    SHARED_VERSION,
    quote_not_reused_in_run,
)

LOCK_PATH = Path(rules.__file__).with_name("rules.lock.json")
LOCK_COMMAND = "supplier-risk rules lock"
BUMP_RULE = "Bump its version in domain/policy/rules.py"
BUMP_SHARED = "Bump SHARED_VERSION in domain/policy/rules.py"

# In rules.py, these are versioned on their own (rules) or are version numbers and rule lists, which
# rules_version already covers. Everything else in the module is shared code.
RULES_PY_SHARED = "domain/policy/rules.py (non-rule code)"
NOT_SHARED_NAMES = {"RECORD_RULES", "RUN_RULES", "SHARED_VERSION", "QUOTE_NOT_REUSED_IN_RUN_VERSION"}
SHARED_MODULES: dict[str, ModuleType] = {
    "domain/policy/text.py": text,
    "domain/policy/context.py": context,
    "domain/policy/engine.py": engine,
}
IMPORTED_CONSTANTS = "imported constants"
POLICY_PACKAGE = "supplier_risk.domain.policy"
POLICY_MODULES: tuple[ModuleType, ...] = (rules, text, context, engine)  # whose imports are scanned


@dataclass(frozen=True)
class LockEntry:
    version: int
    source_sha256: str


@dataclass(frozen=True)
class SharedEntry:
    version: int
    sources: dict[str, str] = field(default_factory=dict)  # component -> sha256


@dataclass(frozen=True)
class Lock:
    shared: SharedEntry | None
    rules: dict[str, LockEntry]


# --- Normalized source hashes -------------------------------------------------------------------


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


def _digest(node: ast.AST) -> str:
    canonical = json.dumps(_canonical(node), sort_keys=True, separators=(",", ":"), default=repr)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _strip_docstrings(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            if node.body and _is_docstring(node.body[0]):
                node.body = node.body[1:]


def source_hash(fn: Callable[..., Any]) -> str:
    """One rule: its function's normalized source, without docstrings, name or decorators."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    func = tree.body[0]
    assert isinstance(func, ast.FunctionDef), f"{fn!r} is not a plain function"
    func.decorator_list = []
    func.name = "_"
    _strip_docstrings(func)
    return _digest(func)


def module_hash(source: str) -> str:
    """A whole module's normalized source, without docstrings."""
    tree = ast.parse(source)
    _strip_docstrings(tree)
    return _digest(tree)


def _is_rule(stmt: ast.stmt, run_rule_names: set[str]) -> bool:
    if not isinstance(stmt, ast.FunctionDef):
        return False
    decorated = any(
        isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "rule" for d in stmt.decorator_list
    )
    return decorated or stmt.name in run_rule_names


def _assigns_only(stmt: ast.stmt, names: set[str]) -> bool:
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, ast.AnnAssign):
        targets = [stmt.target]
    else:
        return False
    return all(isinstance(t, ast.Name) and t.id in names for t in targets)


def rules_shared_hash(source: str, run_rule_names: set[str] | None = None) -> str:
    """rules.py without its rules (hashed one by one), rule lists and version numbers: the
    constants, helpers and rule machinery that rules share."""
    run_rule_names = {quote_not_reused_in_run.__name__} if run_rule_names is None else run_rule_names
    tree = ast.parse(source)
    tree.body = [s for s in tree.body if not _is_rule(s, run_rule_names) and not _assigns_only(s, NOT_SHARED_NAMES)]
    _strip_docstrings(tree)
    return _digest(tree)


# --- Constants imported from outside domain/policy -------------------------------------------------


def imported_names(sources: Iterable[str]) -> list[tuple[str, str]]:
    """(module, name) for every `from X import name` in the sources where X is outside domain/policy."""
    found: set[tuple[str, str]] = set()
    for source in sources:
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module == POLICY_PACKAGE or node.module.startswith(POLICY_PACKAGE + "."):
                    continue
                found.update((node.module, alias.name) for alias in node.names)
    return sorted(found)


def _is_constant(value: Any) -> bool:
    return not (inspect.ismodule(value) or inspect.isclass(value) or callable(value))


def _imported(sources: Iterable[str]) -> dict[str, Any]:
    return {f"{m}.{n}": getattr(importlib.import_module(m), n) for m, n in imported_names(sources)}


def _policy_sources() -> list[str]:
    return [inspect.getsource(m) for m in POLICY_MODULES]


def imported_constants(sources: Iterable[str] | None = None) -> dict[str, Any]:
    """Qualified name -> value of every imported constant (not a module, class or callable)."""
    imported = _imported(_policy_sources() if sources is None else sources)
    return {name: value for name, value in imported.items() if _is_constant(value)}


def imported_callables(sources: Iterable[str] | None = None) -> list[str]:
    """Functions and classes the policy imports from outside domain/policy. Not hashed."""
    imported = _imported(_policy_sources() if sources is None else sources)
    return [name for name, value in imported.items() if not _is_constant(value)]


def _canonical_value(value: Any) -> Any:
    """A constant as plain, ordered data. Unknown types fail loudly instead of hashing a repr."""
    if value is None or isinstance(value, bool | int | float | str):
        return [type(value).__name__, value]
    if isinstance(value, list | tuple):
        return [type(value).__name__, [_canonical_value(v) for v in value]]
    if isinstance(value, set | frozenset):
        items = [_canonical_value(v) for v in value]
        return [type(value).__name__, sorted(items, key=lambda x: json.dumps(x, sort_keys=True))]
    if isinstance(value, dict):
        pairs = [[_canonical_value(k), _canonical_value(v)] for k, v in value.items()]
        return ["dict", sorted(pairs, key=lambda x: json.dumps(x, sort_keys=True))]
    if isinstance(value, re.Pattern):
        return ["Pattern", value.pattern, value.flags]
    raise TypeError(f"no canonical form for imported constant of type {type(value).__name__}: add one")


def constants_hash(constants: dict[str, Any]) -> str:
    canonical = json.dumps(
        [[name, _canonical_value(constants[name])] for name in sorted(constants)], separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- The lock from the code ------------------------------------------------------------------------


def current_rules() -> dict[str, tuple[int, Callable[..., Any]]]:
    """Every rule in evaluation order: id -> (version, the function that implements it)."""
    out: dict[str, tuple[int, Callable[..., Any]]] = {r.id: (r.version, r.check) for r in RECORD_RULES}
    out[QUOTE_NOT_REUSED_IN_RUN] = (QUOTE_NOT_REUSED_IN_RUN_VERSION, quote_not_reused_in_run)
    return out


def current_shared() -> SharedEntry:
    sources = {name: module_hash(inspect.getsource(module)) for name, module in SHARED_MODULES.items()}
    sources[RULES_PY_SHARED] = rules_shared_hash(inspect.getsource(rules))
    sources[IMPORTED_CONSTANTS] = constants_hash(imported_constants())
    return SharedEntry(SHARED_VERSION, sources)


def current_entries(
    rule_set: dict[str, tuple[int, Callable[..., Any]]] | None = None,
) -> dict[str, LockEntry]:
    rule_set = current_rules() if rule_set is None else rule_set
    return {rule_id: LockEntry(version, source_hash(fn)) for rule_id, (version, fn) in rule_set.items()}


def current_lock() -> Lock:
    return Lock(current_shared(), current_entries())


# --- The lockfile ---------------------------------------------------------------------------------------


def read_lock(path: Path | None = None) -> Lock:
    path = path or LOCK_PATH
    if not path.exists():
        return Lock(None, {})
    data = json.loads(path.read_text())
    shared = data.get("shared")
    return Lock(
        SharedEntry(shared["version"], dict(shared["sources"])) if shared else None,
        {rule_id: LockEntry(e["version"], e["source_sha256"]) for rule_id, e in data["rules"].items()},
    )


def render_lock(lock_: Lock) -> str:
    data: dict[str, Any] = {
        "generated_by": LOCK_COMMAND,
        "note": "Versions and hashes of the normalized policy source. Change a rule's logic -> bump its version; "
        "change shared policy code -> bump SHARED_VERSION (both in domain/policy/rules.py) -> run the command above.",
    }
    if lock_.shared is not None:
        data["shared"] = {"version": lock_.shared.version, "sources": lock_.shared.sources}
    data["rules"] = {rid: {"version": e.version, "source_sha256": e.source_sha256} for rid, e in lock_.rules.items()}
    return json.dumps(data, indent=2) + "\n"


# --- Checks ------------------------------------------------------------------------------------------------


def unbumped_changes(current: Lock, locked: Lock) -> list[str]:
    """Code that changed while its version didn't go up. These would make rules_version lie."""
    problems = []
    cur_s, old_s = current.shared, locked.shared
    if cur_s is not None and old_s is not None:
        if cur_s.version < old_s.version:
            problems.append(f"SHARED_VERSION went down from {old_s.version} to {cur_s.version}")
        elif cur_s.version == old_s.version:
            both = cur_s.sources.keys() & old_s.sources.keys()
            changed = sorted(k for k in both if cur_s.sources[k] != old_s.sources[k])
            if changed:
                problems.append(
                    f"shared policy code changed ({', '.join(changed)}) but SHARED_VERSION is still "
                    f"{cur_s.version}. {BUMP_SHARED}, then run `{LOCK_COMMAND}`."
                )
    for rule_id, cur in current.rules.items():
        old = locked.rules.get(rule_id)
        if old is None:
            continue
        if cur.version < old.version:
            problems.append(f"{rule_id}: version went down from {old.version} to {cur.version}")
        elif cur.source_sha256 != old.source_sha256 and cur.version == old.version:
            problems.append(
                f"{rule_id}: its source changed but its version is still {cur.version}. "
                f"{BUMP_RULE}, then run `{LOCK_COMMAND}`."
            )
    return problems


def check_lock(current: Lock, locked: Lock) -> list[str]:
    """Everything that makes the lockfile disagree with the code; empty when it is current."""
    problems = unbumped_changes(current, locked)
    run = f"Run `{LOCK_COMMAND}`."
    cur_s, old_s = current.shared, locked.shared
    if cur_s is not None:
        if old_s is None:
            problems.append(f"shared policy code is not in the lockfile. {run}")
        else:
            if cur_s.version > old_s.version:
                problems.append(f"SHARED_VERSION bumped to {cur_s.version} (lockfile has {old_s.version}). {run}")
            if cur_s.sources.keys() != old_s.sources.keys():
                problems.append(f"the set of shared policy code changed. {run}")
    for rule_id, cur in current.rules.items():
        old = locked.rules.get(rule_id)
        if old is None:
            problems.append(f"{rule_id}: new rule, not in the lockfile. {run}")
        elif cur.version > old.version:
            problems.append(f"{rule_id}: version bumped to {cur.version} (lockfile has {old.version}). {run}")
    for rule_id in sorted(locked.rules.keys() - current.rules.keys()):
        problems.append(f"{rule_id}: in the lockfile but no longer a rule. {run}")
    return problems


class LockRefused(Exception):
    """Code changed without a version bump; the lockfile was left as it was."""


def lock(path: Path | None = None, current: Lock | None = None) -> list[str]:
    """Rewrite the lockfile from the code. Refuses (LockRefused) if anything changed without a
    version bump. Returns one line per change it recorded."""
    path = path or LOCK_PATH
    current = current_lock() if current is None else current
    locked = read_lock(path)
    refused = unbumped_changes(current, locked)
    if refused:
        raise LockRefused("\n".join(refused))
    changes = []
    if current.shared is not None and current.shared != locked.shared:
        if locked.shared is None:
            changes.append(f"added shared v{current.shared.version}")
        else:
            cur_keys, old_keys = current.shared.sources.keys(), locked.shared.sources.keys()
            parts = [f"+{k}" for k in sorted(cur_keys - old_keys)] + [f"-{k}" for k in sorted(old_keys - cur_keys)]
            version = f"v{locked.shared.version} -> v{current.shared.version}"
            changes.append(f"updated shared {version}" + (f" (components: {', '.join(parts)})" if parts else ""))
    for rule_id, cur in current.rules.items():
        old = locked.rules.get(rule_id)
        if old is None:
            changes.append(f"added {rule_id} v{cur.version}")
        elif old != cur:
            changes.append(f"updated {rule_id} v{old.version} -> v{cur.version}")
    changes += [f"removed {rule_id}" for rule_id in sorted(locked.rules.keys() - current.rules.keys())]
    path.write_text(render_lock(current))
    return changes
