"""Add governed investigation state and append-only audit ledger.

Revision ID: 20260808_0002
Revises: 20260804_0001
Create Date: 2026-08-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260808_0002"
down_revision = "20260804_0001"
branch_labels = None
depends_on = None


def _column_names(table_name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table_name)}


def upgrade() -> None:
    existing_columns = _column_names("investigations")
    if "reasoning_phase" not in existing_columns:
        op.add_column(
            "investigations",
            sa.Column("reasoning_phase", sa.String(length=32), nullable=False, server_default="preflight"),
        )

    evidence_columns = _column_names("investigation_evidence")
    for column in (
        sa.Column("source_type", sa.String(length=40), nullable=False, server_default="legacy"),
        sa.Column("action_name", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("action_arguments", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("observation", sa.String(length=1000), nullable=False, server_default=""),
    ):
        if column.name not in evidence_columns:
            op.add_column("investigation_evidence", column)

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    if "investigation_hypotheses" not in existing_tables:
        op.create_table(
            "investigation_hypotheses",
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("investigation_id", sa.String(length=40), nullable=False),
            sa.Column("code", sa.String(length=100), nullable=False),
            sa.Column("statement", sa.String(length=1000), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
            sa.Column("source_decision_id", sa.String(length=80), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        )
        op.create_index("ix_investigation_hypotheses_investigation_id", "investigation_hypotheses", ["investigation_id"])
    if "investigation_model_decisions" not in existing_tables:
        op.create_table(
            "investigation_model_decisions",
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("investigation_id", sa.String(length=40), nullable=False),
            sa.Column("decision_type", sa.String(length=40), nullable=False),
            sa.Column("current_focus", sa.String(length=1000), nullable=False),
            sa.Column("reason_summary", sa.String(length=2000), nullable=False),
            sa.Column("tool_name", sa.String(length=80), nullable=False, server_default=""),
            sa.Column("tool_arguments", sa.JSON(), nullable=False),
            sa.Column("expected_signal", sa.String(length=1000), nullable=False, server_default=""),
            sa.Column("supporting_evidence_ids", sa.JSON(), nullable=False),
            sa.Column("conflicting_evidence_ids", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        )
        op.create_index(
            "ix_investigation_model_decisions_investigation_id",
            "investigation_model_decisions",
            ["investigation_id"],
        )
    if "investigation_context_snapshots" not in existing_tables:
        op.create_table(
            "investigation_context_snapshots",
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("investigation_id", sa.String(length=40), nullable=False),
            sa.Column("decision_id", sa.String(length=80), nullable=True),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("investigation_id", "sequence", name="uq_investigation_context_sequence"),
        )
        op.create_index(
            "ix_investigation_context_snapshots_investigation_id",
            "investigation_context_snapshots",
            ["investigation_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())
    for table_name in (
        "investigation_context_snapshots",
        "investigation_model_decisions",
        "investigation_hypotheses",
    ):
        if table_name in existing_tables:
            op.drop_table(table_name)

    evidence_columns = _column_names("investigation_evidence")
    for column_name in ("observation", "action_arguments", "action_name", "source_type"):
        if column_name in evidence_columns:
            op.drop_column("investigation_evidence", column_name)
    if "reasoning_phase" in _column_names("investigations"):
        op.drop_column("investigations", "reasoning_phase")
