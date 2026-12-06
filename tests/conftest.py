"""Fixtures for every test. No test may reach Gemini, and no test touches the real database under var/."""

import pytest
from google.adk.models import Gemini

from supplier_risk import config
from supplier_risk.adapters.persistence.files.run_files import read_run
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.application.master_data import import_orders
from supplier_risk.application.runs import import_run
from tests.support.db import fresh_database


@pytest.fixture(autouse=True)
def no_live_gemini(monkeypatch):
    async def boom(self, llm_request, stream=False):
        raise AssertionError("a test tried to call live Gemini")
        yield  # pragma: no cover

    monkeypatch.setattr(Gemini, "generate_content_async", boom)


@pytest.fixture(autouse=True)
def isolated_database(tmp_path_factory, monkeypatch):
    """DATABASE_URL points at a per-test SQLite file (not migrated) unless a test asks for db_url."""
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite:///{tmp_path_factory.mktemp('db') / 'unmigrated.db'}")


@pytest.fixture
def db_url(tmp_path, monkeypatch) -> str:
    """An empty, migrated SQLite database, set as DATABASE_URL."""
    url = fresh_database("sqlite", tmp_path)
    monkeypatch.setattr(config, "DATABASE_URL", url)
    return url


@pytest.fixture
def seeded_db(db_url) -> str:
    """db_url with the suppliers CSV and the committed sample run imported (what `db seed` does)."""
    import_orders(SqlUnitOfWork(db_url), CsvSupplierSource(config.DATA_CSV).orders())
    import_run(SqlUnitOfWork(db_url), read_run(config.SAMPLE_RUN_PATH))
    return db_url
