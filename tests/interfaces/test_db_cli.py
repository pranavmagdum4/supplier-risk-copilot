"""supplier-risk db: init, import-suppliers, import-run (idempotent) and seed."""

import pytest
import sqlalchemy as sa

from supplier_risk import config
from supplier_risk.adapters.persistence.sql.engine import engine_for
from supplier_risk.interfaces.cli import main as cli
from tests.support.db import sqlite_url

TABLES = (
    "supplier", "purchase_order", "evidence_key", "evidence", "evidence_validation",
    "assessment_run", "run_evidence", "supplier_score", "brief",
)  # fmt: skip


def counts() -> dict[str, int]:
    with engine_for(config.DATABASE_URL).connect() as c:
        return {t: c.execute(sa.text(f"SELECT count(*) FROM {t}")).scalar() for t in TABLES}


def content() -> list:
    with engine_for(config.DATABASE_URL).connect() as c:
        return [c.execute(sa.text(f"SELECT * FROM {t} ORDER BY 1")).all() for t in TABLES if t != "supplier"]


@pytest.fixture
def new_db(tmp_path, monkeypatch) -> str:
    url = sqlite_url(tmp_path)
    monkeypatch.setattr(config, "DATABASE_URL", url)
    return url


def test_seed_creates_and_fills_the_database(new_db, capsys):
    cli.main(["db", "seed"])
    out = capsys.readouterr().out
    assert (
        "at the latest schema" in out
        and "8 supplier(s) in" in out
        and "8 added or updated" in out
        and "imported: run sample_2026-11-30" in out
    )
    assert counts() == {
        "supplier": 8, "purchase_order": 8, "evidence_key": 34, "evidence": 60, "evidence_validation": 28,
        "assessment_run": 1, "run_evidence": 61, "supplier_score": 8, "brief": 1,
    }  # fmt: skip


def test_seeding_and_importing_again_changes_nothing(new_db, capsys):
    cli.main(["db", "seed"])
    before_counts, before = counts(), content()
    cli.main(["db", "seed"])
    cli.main(["db", "import-run", str(config.SAMPLE_RUN_PATH)])
    out = capsys.readouterr().out
    assert "unchanged: run sample_2026-11-30" in out and "0 added or updated, 8 unchanged" in out
    assert counts() == before_counts and content() == before


def test_import_run_refuses_a_different_run_under_an_existing_id(new_db, tmp_path):
    cli.main(["db", "seed"])
    changed = tmp_path / "changed.json"
    changed.write_text(config.SAMPLE_RUN_PATH.read_text().replace('"warnings": [', '"warnings": ["edited",', 1))
    with pytest.raises(SystemExit, match="not imported: a different run sample_2026-11-30"):
        cli.main(["db", "import-run", str(changed)])


def test_init_then_import_suppliers(new_db, tmp_path, capsys):
    cli.main(["db", "init"])
    assert counts()["supplier"] == 0
    csv = tmp_path / "two.csv"
    csv.write_text("\n".join(config.DATA_CSV.read_text().splitlines()[:3]) + "\n")
    cli.main(["db", "import-suppliers", str(csv)])
    assert counts()["supplier"] == 2 and "2 added or updated" in capsys.readouterr().out
