"""Databases for tests: a fresh SQLite file, or the PostgreSQL at TEST_POSTGRES_URL (skipped when unset)."""

import os

import pytest
import sqlalchemy as sa

from supplier_risk.adapters.persistence.sql import migrate
from supplier_risk.adapters.persistence.sql.engine import engine_for

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
IN_CI = os.environ.get("CI") == "true"  # GitHub Actions: PostgreSQL tests must run, not skip


def sqlite_url(tmp_path) -> str:
    return f"sqlite:///{tmp_path / 'test.db'}"


def reset_postgres(url: str) -> None:
    """An empty public schema: drop everything, including the migrations' trigger function."""
    engine = engine_for(url)
    engine.dispose()
    with engine.begin() as c:
        c.execute(sa.text("DROP SCHEMA public CASCADE"))
        c.execute(sa.text("CREATE SCHEMA public"))


def fresh_database(kind: str, tmp_path) -> str:
    """A migrated, empty database of the given kind ("sqlite" or "postgres"); returns its URL."""
    if kind == "postgres":
        if not POSTGRES_URL:
            if IN_CI:
                pytest.fail("TEST_POSTGRES_URL is not set in CI: PostgreSQL tests would be skipped")
            pytest.skip("set TEST_POSTGRES_URL to run PostgreSQL tests")
        reset_postgres(POSTGRES_URL)
        url = POSTGRES_URL
    else:
        url = sqlite_url(tmp_path)
    migrate.upgrade(url)
    return url
