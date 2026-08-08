"""Add safe observable model decision metadata.

Revision ID: 20260808_0005
Revises: 20260808_0004
Create Date: 2026-08-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260808_0005"
down_revision = "20260808_0004"
branch_labels = None
depends_on = None


def _column_names(table_name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table_name)}


def upgrade() -> None:
    existing = _column_names("investigation_model_decisions")
    for column in (
        sa.Column("provider", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("trace_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("request_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("repair_attempted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_type", sa.String(length=80), nullable=False, server_default=""),
    ):
        if column.name not in existing:
            op.add_column("investigation_model_decisions", column)


def downgrade() -> None:
    existing = _column_names("investigation_model_decisions")
    for name in (
        "error_type",
        "repair_attempted",
        "request_ids",
        "attempt_count",
        "trace_id",
        "model",
        "provider",
    ):
        if name in existing:
            op.drop_column("investigation_model_decisions", name)
