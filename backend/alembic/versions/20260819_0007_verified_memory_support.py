"""Track independently verified support for stable memory promotion.

Revision ID: 20260819_0007
Revises: 20260809_0006
Create Date: 2026-08-19
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260819_0007"
down_revision = "20260809_0006"
branch_labels = None
depends_on = None


def _column_names(table_name: str) -> set[str]:
    return {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(table_name)
    }


def upgrade() -> None:
    table_names = set(sa.inspect(op.get_bind()).get_table_names())
    if "incident_memories" not in table_names:
        return
    if "verified_support_investigation_ids" not in _column_names("incident_memories"):
        op.add_column(
            "incident_memories",
            sa.Column(
                "verified_support_investigation_ids",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[]'"),
            ),
        )
    if "memory_supports" not in table_names:
        op.create_table(
            "memory_supports",
            sa.Column("id", sa.String(length=80), nullable=False),
            sa.Column("memory_id", sa.String(length=80), nullable=False),
            sa.Column("investigation_id", sa.String(length=80), nullable=False),
            sa.Column("verification", sa.String(length=24), nullable=False),
            sa.Column("subject", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("predicate", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("value", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("provenance_ids", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["memory_id"], ["incident_memories.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "memory_id",
                "investigation_id",
                name="uq_memory_support_investigation",
            ),
        )
        op.create_index(
            "ix_memory_supports_memory_id", "memory_supports", ["memory_id"]
        )
        op.create_index(
            "ix_memory_supports_investigation_id",
            "memory_supports",
            ["investigation_id"],
        )
        op.create_index(
            "ix_memory_supports_verification",
            "memory_supports",
            ["verification"],
        )
        op.create_index(
            "ix_memory_supports_subject", "memory_supports", ["subject"]
        )


def downgrade() -> None:
    table_names = set(sa.inspect(op.get_bind()).get_table_names())
    if "memory_supports" in table_names:
        op.drop_table("memory_supports")
    if "incident_memories" not in table_names:
        return
    if "verified_support_investigation_ids" in _column_names("incident_memories"):
        op.drop_column("incident_memories", "verified_support_investigation_ids")
