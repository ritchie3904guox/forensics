"""Add lifecycle-managed incident memory fields.

Revision ID: 20260808_0003
Revises: 20260808_0002
Create Date: 2026-08-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260808_0003"
down_revision = "20260808_0002"
branch_labels = None
depends_on = None


def _column_names(table_name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table_name)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "incident_memories" not in set(inspector.get_table_names()):
        op.create_table(
            "incident_memories",
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("fingerprint", sa.String(length=64), nullable=False),
            sa.Column("investigation_id", sa.String(length=80), nullable=False),
            sa.Column("text", sa.String(length=4000), nullable=False),
            sa.Column("memory_type", sa.String(length=40), nullable=False),
            sa.Column("verification", sa.String(length=24), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False),
            sa.Column("provenance_ids", sa.JSON(), nullable=False),
            sa.Column("tags", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("semantic_key", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("support_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("support_investigation_ids", sa.JSON(), nullable=False),
            sa.Column("supersedes_id", sa.String(length=80), nullable=True),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("indexed_revision", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("fingerprint"),
        )
        op.create_index("ix_incident_memories_fingerprint", "incident_memories", ["fingerprint"], unique=True)
        op.create_index("ix_incident_memories_investigation_id", "incident_memories", ["investigation_id"])
        op.create_index("ix_incident_memories_verification", "incident_memories", ["verification"])
        op.create_index("ix_incident_memories_semantic_key", "incident_memories", ["semantic_key"])
    else:
        existing = _column_names("incident_memories")
        columns = (
            sa.Column("semantic_key", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("support_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("support_investigation_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("supersedes_id", sa.String(length=80), nullable=True),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("indexed_revision", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        )
        for column in columns:
            if column.name not in existing:
                op.add_column("incident_memories", column)
        indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("incident_memories")}
        if "ix_incident_memories_semantic_key" not in indexes:
            op.create_index("ix_incident_memories_semantic_key", "incident_memories", ["semantic_key"])

    if "memory_conflicts" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "memory_conflicts",
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("memory_id", sa.String(length=80), nullable=False),
            sa.Column("conflicting_memory_id", sa.String(length=80), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["memory_id"], ["incident_memories.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["conflicting_memory_id"], ["incident_memories.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("memory_id", "conflicting_memory_id", name="uq_memory_conflict_pair"),
        )


def downgrade() -> None:
    if "incident_memories" not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("incident_memories")}
    if "ix_incident_memories_semantic_key" in indexes:
        op.drop_index("ix_incident_memories_semantic_key", table_name="incident_memories")
    existing = _column_names("incident_memories")
    for name in (
        "indexed_at",
        "indexed_revision",
        "revision",
        "supersedes_id",
        "support_investigation_ids",
        "support_count",
        "semantic_key",
    ):
        if name in existing:
            op.drop_column("incident_memories", name)
