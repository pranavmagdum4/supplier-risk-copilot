"""Write requirements.txt from pyproject.toml (the source of truth), or check that it is current.

Usage: python scripts/gen_requirements.py [--check]
"""

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
REQUIREMENTS = ROOT / "requirements.txt"


def render() -> str:
    project = tomllib.loads(PYPROJECT.read_text())["project"]
    lines = [
        "# Generated from pyproject.toml by scripts/gen_requirements.py. Edit pyproject.toml, not this file.",
        "# Same as pip install -e '.[dev]', with every direct dependency pinned.",
        "",
        "# Runtime",
        *project["dependencies"],
        "",
        "# Development: tests, lint, types, architecture checks",
        *project["optional-dependencies"]["dev"],
        "",
        "# This project (editable)",
        "-e .",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if requirements.txt is out of date")
    args = parser.parse_args()
    text = render()
    if args.check:
        if REQUIREMENTS.read_text() != text:
            sys.exit("requirements.txt is out of date: run python scripts/gen_requirements.py")
        print("requirements.txt is current")
        return
    REQUIREMENTS.write_text(text)
    print(f"wrote {REQUIREMENTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
