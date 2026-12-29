"""Findings inbox decisions.

Each finding from a flow run, a usability review, a confirmed Explorer finding or a failed test run is decided once
by a person: defect, improvement, question or not an issue. The decision keeps a copy of the finding's title,
detail and evidence links so reports still show it after the run that produced it is hidden or rerun.

Revision ID: 0005_finding_decisions
Revises: 0004_environment_test_writes
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

from app.migration_helpers import has_index, has_table

revision = "0005_finding_decisions"
down_revision = "0004_environment_test_writes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not has_table("finding_decisions"):
        op.create_table(
            "finding_decisions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(16), nullable=False),
            sa.Column("source_key", sa.Text(), nullable=False),
            sa.Column("decision", sa.String(16), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("severity", sa.String(16), nullable=True),
            sa.Column("title", sa.Text(), nullable=False),
            sa.Column("detail", sa.Text(), nullable=False, server_default=""),
            sa.Column("evidence_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not has_index("finding_decisions", "ix_finding_decisions_project_id"):
        op.create_index("ix_finding_decisions_project_id", "finding_decisions", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_finding_decisions_project_id", table_name="finding_decisions")
    op.drop_table("finding_decisions")
