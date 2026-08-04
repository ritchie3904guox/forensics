"""ExperimentOps domain baseline.

Revision ID: 20260804_0001
Revises: None
Create Date: 2026-08-04
"""
from __future__ import annotations

from alembic import op

from app.experiment_store import ExperimentBase


revision = "20260804_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    ExperimentBase.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    ExperimentBase.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
