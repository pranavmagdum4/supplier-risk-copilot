"""The domain layer stays pure: no clock reads and no file or network I/O (imports are checked by import-linter)."""

import ast
from pathlib import Path

import supplier_risk.domain as domain

FORBIDDEN_CALLS = {
    "now",
    "today",
    "utcnow",
    "time",
    "monotonic",
    "open",
    "read_text",
    "write_text",
    "read_bytes",
    "write_bytes",
    "urlopen",
    "getenv",
}


def test_domain_makes_no_clock_or_io_calls():
    found = []
    for path in Path(domain.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                if name in FORBIDDEN_CALLS:
                    found.append(f"{path.name}:{node.lineno} {name}()")
    assert found == []
