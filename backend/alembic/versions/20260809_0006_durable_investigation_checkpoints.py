"""Add durable Planner investigation checkpoints.

Revision ID: 20260809_0006
Revises: 20260808_0005
Create Date: 2026-08-09
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260809_0006"
down_revision = "20260808_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "investigation_checkpoints" in inspector.get_table_names():
        return
    op.create_table(
        "investigation_checkpoints",
        sa.Column("investigation_id", sa.String(length=40), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        sa.Column("budget_remaining", sa.Float(), nullable=False),
        sa.Column("step_sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model_decision_sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("resume_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("investigation_id"),
    )
    op.create_index(
        "ix_investigation_checkpoints_status",
        "investigation_checkpoints",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "investigation_checkpoints" not in inspector.get_table_names():
        return
    op.drop_index("ix_investigation_checkpoints_status", table_name="investigation_checkpoints")
    op.drop_table("investigation_checkpoints")
