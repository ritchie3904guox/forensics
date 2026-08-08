"""Add materialized recovery metric windows.

Revision ID: 20260808_0004
Revises: 20260808_0003
Create Date: 2026-08-08
"""
from __future__ import annotations

from datetime import datetime, timezone
import json

import sqlalchemy as sa
from alembic import op


revision = "20260808_0004"
down_revision = "20260808_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table_name = "experiment_metric_windows"
    if table_name not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            table_name,
            sa.Column("id", sa.String(length=80), primary_key=True),
            sa.Column("experiment_id", sa.String(length=80), nullable=False),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=24), nullable=False),
            sa.Column("action", sa.String(length=80), nullable=False, server_default=""),
            sa.Column("control", sa.JSON(), nullable=False),
            sa.Column("treatment", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["experiment_id"], ["experiments.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("experiment_id", "sequence", name="uq_experiment_metric_window_sequence"),
        )
        op.create_index(
            "ix_experiment_metric_windows_experiment_id",
            table_name,
            ["experiment_id"],
        )

    metric_windows = sa.table(
        table_name,
        sa.column("id", sa.String(length=80)),
        sa.column("experiment_id", sa.String(length=80)),
        sa.column("sequence", sa.Integer()),
        sa.column("kind", sa.String(length=24)),
        sa.column("action", sa.String(length=80)),
        sa.column("control", sa.JSON()),
        sa.column("treatment", sa.JSON()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    bind = op.get_bind()
    existing = set(bind.execute(sa.text(f"SELECT experiment_id FROM {table_name}")).scalars())
    rows = []
    for experiment_id, raw_payload in bind.execute(sa.text("SELECT id, public_payload FROM experiments")):
        if experiment_id in existing:
            continue
        payload = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
        rows.append(
            {
                "id": f"window_{experiment_id}_baseline",
                "experiment_id": experiment_id,
                "sequence": 0,
                "kind": "baseline",
                "action": "",
                "control": payload["control"],
                "treatment": payload["treatment"],
                "created_at": datetime.now(timezone.utc),
            }
        )
    if rows:
        op.bulk_insert(metric_windows, rows)


def downgrade() -> None:
    if "experiment_metric_windows" not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.drop_index("ix_experiment_metric_windows_experiment_id", table_name="experiment_metric_windows")
    op.drop_table("experiment_metric_windows")
