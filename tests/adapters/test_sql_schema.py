"""The migrations build the schema the models describe, and the database itself keeps evidence immutable."""

import os
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from supplier_risk.adapters.persistence.sql import migrate
from supplier_risk.adapters.persistence.sql.engine import engine_for
from supplier_risk.adapters.persistence.sql.orm import Base
from tests.support.db import fresh_database

KINDS = ["sqlite", "postgres"]


@pytest.mark.parametrize("kind", KINDS)
def test_migrations_match_the_models(kind, tmp_path):
    url = fresh_database(kind, tmp_path)
    migrate.check(url)  # raises if autogenerate finds a diff
    tables = set(sa.inspect(engine_for(url)).get_table_names()) - {"alembic_version"}
    assert tables == set(Base.metadata.tables) == {
        "supplier", "purchase_order", "evidence_key", "evidence", "evidence_validation",
        "assessment_run", "run_evidence", "supplier_score", "brief",
    }  # fmt: skip


def _insert_evidence(conn) -> None:
    now = str(datetime.now(UTC))  # ISO text: no driver datetime adapters needed
    key_id = conn.execute(
        sa.text(
            "INSERT INTO evidence_key (grain, key_json, key_hash, scope, created_at) "
            "VALUES ('country', '[\"Taiwan\"]', :h, 'country|Taiwan', :n) RETURNING id"
        ),
        {"h": os.urandom(8).hex(), "n": now},
    ).scalar()
    conn.execute(
        sa.text(
            "INSERT INTO evidence (content_hash, key_id, signal_id, source, source_verified, retrieved_at, created_at) "
            "VALUES (:h, :k, 'G1', 'https://example.org', false, :n, :n)"
        ),
        {"h": os.urandom(8).hex(), "k": key_id, "n": now},
    )


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("statement", ["UPDATE evidence SET quote = 'changed'", "DELETE FROM evidence"])
def test_the_database_rejects_updates_and_deletes_of_evidence(kind, statement, tmp_path):
    engine = engine_for(fresh_database(kind, tmp_path))
    with engine.begin() as conn:
        _insert_evidence(conn)
    with pytest.raises(sa.exc.DBAPIError, match="evidence is immutable"):
        with engine.begin() as conn:
            conn.execute(sa.text(statement))
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*), max(quote) FROM evidence")).one() == (1, None)


def test_sqlite_uses_wal_and_foreign_keys(tmp_path):
    engine = engine_for(fresh_database("sqlite", tmp_path))
    with engine.connect() as conn:
        assert conn.execute(sa.text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(sa.text("PRAGMA foreign_keys")).scalar() == 1
        with pytest.raises(sa.exc.IntegrityError):
            conn.execute(
                sa.text(
                    "INSERT INTO run_evidence (run_id, position, evidence_id, supplier_id) VALUES ('no', 0, 1, 'x')"
                )
            )
