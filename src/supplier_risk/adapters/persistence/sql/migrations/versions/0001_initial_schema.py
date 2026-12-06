"""Initial schema (M1): master data, immutable evidence, versioned validations, runs and snapshots.

Evidence is append-only. Triggers reject UPDATE and DELETE on it, in PostgreSQL and in SQLite.

Revision ID: 0001
Revises:
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from supplier_risk.adapters.persistence.sql.orm import TZDateTime

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IMMUTABLE = "evidence is immutable: record a new evidence row or a new validation instead"


def _create_immutability_triggers() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute(
            "CREATE FUNCTION evidence_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ "
            f"BEGIN RAISE EXCEPTION '{IMMUTABLE} (% rejected)', TG_OP; END; $$"
        )
        op.execute(
            "CREATE TRIGGER evidence_no_update_or_delete BEFORE UPDATE OR DELETE ON evidence "
            "FOR EACH ROW EXECUTE FUNCTION evidence_immutable()"
        )
    elif dialect == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER evidence_no_{action.lower()} BEFORE {action} ON evidence "
                f"BEGIN SELECT RAISE(ABORT, '{IMMUTABLE}'); END"
            )


def _drop_immutability_triggers() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS evidence_no_update_or_delete ON evidence")
        op.execute("DROP FUNCTION IF EXISTS evidence_immutable()")
    elif dialect == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS evidence_no_update")
        op.execute("DROP TRIGGER IF EXISTS evidence_no_delete")


def upgrade() -> None:
    op.create_table(
        "assessment_run",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("rules_version", sa.String(length=160), nullable=False),
        sa.Column("reference_version", sa.String(length=32), nullable=True),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("derived_from", sa.String(length=128), nullable=True),
        sa.Column("created_at", TZDateTime(), nullable=True),
        sa.Column("recorded_at", TZDateTime(), nullable=False),
        sa.Column("suppliers", sa.JSON(), nullable=False),
        sa.Column("models", sa.JSON(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("failed_scopes", sa.JSON(), nullable=False),
        sa.Column("call_log", sa.JSON(), nullable=False),
        sa.Column("grounding_sources", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("assessment_run", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_assessment_run_created_at"), ["created_at"], unique=False)

    op.create_table(
        "evidence_key",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("grain", sa.String(length=32), nullable=False),
        sa.Column("key_json", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("created_at", TZDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("grain", "key_hash", name="uq_evidence_key_grain_hash"),
    )
    op.create_table(
        "supplier",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("item_category", sa.String(length=100), nullable=False),
        sa.Column("hs_code", sa.String(length=20), nullable=False),
        sa.Column("origin_country", sa.String(length=100), nullable=False),
        sa.Column("origin_port", sa.String(length=100), nullable=False),
        sa.Column("otd_rate_12m", sa.Float(), nullable=True),
        sa.Column("alternate_qualified", sa.Boolean(), nullable=True),
        sa.Column("updated_at", TZDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "brief",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("draft", sa.JSON(), nullable=True),
        sa.Column("markdown", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["assessment_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_table(
        "evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("key_id", sa.Integer(), nullable=False),
        sa.Column("signal_id", sa.String(length=4), nullable=False),
        sa.Column("record_id", sa.String(length=64), nullable=True),
        sa.Column("value_num", sa.Float(), nullable=True),
        sa.Column("value_bool", sa.Boolean(), nullable=True),
        sa.Column("level", sa.String(length=10), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_title", sa.Text(), nullable=True),
        sa.Column("source_domain", sa.String(length=255), nullable=True),
        sa.Column("source_verified", sa.Boolean(), nullable=False),
        sa.Column("evidence_date", sa.Date(), nullable=True),
        sa.Column("date_basis", sa.String(length=16), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("value_basis", sa.String(length=16), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("retrieved_at", TZDateTime(), nullable=False),
        sa.Column("created_at", TZDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["key_id"],
            ["evidence_key.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_hash"),
    )
    with op.batch_alter_table("evidence", schema=None) as batch_op:
        batch_op.create_index("ix_evidence_key_signal_retrieved", ["key_id", "signal_id", "retrieved_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_evidence_record_id"), ["record_id"], unique=False)

    op.create_table(
        "purchase_order",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("supplier_id", sa.String(length=64), nullable=False),
        sa.Column("destination_site", sa.String(length=100), nullable=False),
        sa.Column("destination_country", sa.String(length=100), nullable=False),
        sa.Column("value_usd", sa.Float(), nullable=True),
        sa.Column("promised_date", sa.Date(), nullable=True),
        sa.Column("current_eta", sa.Date(), nullable=True),
        sa.Column("required_on_site", sa.Date(), nullable=True),
        sa.Column("updated_at", TZDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["supplier.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("purchase_order", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_purchase_order_supplier_id"), ["supplier_id"], unique=False)

    op.create_table(
        "supplier_score",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("supplier_id", sa.String(length=64), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=True),
        sa.Column("band", sa.String(length=16), nullable=True),
        sa.Column("coverage", sa.Float(), nullable=False),
        sa.Column("known_signals", sa.Integer(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["assessment_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "supplier_id"),
        sa.UniqueConstraint("run_id", "rank", name="uq_supplier_score_run_rank"),
    )
    op.create_table(
        "evidence_validation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", sa.Integer(), nullable=False),
        sa.Column("rules_version", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("rule_ids", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("source_tier", sa.Integer(), nullable=True),
        sa.Column("level_warning", sa.Text(), nullable=True),
        sa.Column("created_at", TZDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["evidence.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_id", "rules_version", name="uq_evidence_validation_evidence_rules"),
    )
    with op.batch_alter_table("evidence_validation", schema=None) as batch_op:
        batch_op.create_index("ix_evidence_validation_rules_version", ["rules_version"], unique=False)

    op.create_table(
        "run_evidence",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("evidence_id", sa.Integer(), nullable=False),
        sa.Column("supplier_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["evidence.id"],
        ),
        sa.ForeignKeyConstraint(["run_id"], ["assessment_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "position"),
    )
    with op.batch_alter_table("run_evidence", schema=None) as batch_op:
        batch_op.create_index("ix_run_evidence_evidence", ["evidence_id"], unique=False)

    _create_immutability_triggers()


def downgrade() -> None:
    _drop_immutability_triggers()
    with op.batch_alter_table("run_evidence", schema=None) as batch_op:
        batch_op.drop_index("ix_run_evidence_evidence")

    op.drop_table("run_evidence")
    with op.batch_alter_table("evidence_validation", schema=None) as batch_op:
        batch_op.drop_index("ix_evidence_validation_rules_version")

    op.drop_table("evidence_validation")
    op.drop_table("supplier_score")
    with op.batch_alter_table("purchase_order", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_purchase_order_supplier_id"))

    op.drop_table("purchase_order")
    with op.batch_alter_table("evidence", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_evidence_record_id"))
        batch_op.drop_index("ix_evidence_key_signal_retrieved")

    op.drop_table("evidence")
    op.drop_table("brief")
    op.drop_table("supplier")
    op.drop_table("evidence_key")
    with op.batch_alter_table("assessment_run", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_assessment_run_created_at"))

    op.drop_table("assessment_run")
