"""Imported UAT result rounds.

Each imported UAT results file becomes one row. Screenshots live in the project folder under evidence/uat/<id>.

Revision ID: 0006_uat_rounds
Revises: 0005_finding_decisions
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

from app.migration_helpers import has_index, has_table

revision = "0006_uat_rounds"
down_revision = "0005_finding_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not has_table("uat_rounds"):
        op.create_table(
            "uat_rounds",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("round_key", sa.String(80), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("file_hash", sa.String(64), nullable=False),
            sa.Column("summary_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("results_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("screenshots", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not has_index("uat_rounds", "ix_uat_rounds_project_id"):
        op.create_index("ix_uat_rounds_project_id", "uat_rounds", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_uat_rounds_project_id", table_name="uat_rounds")
    op.drop_table("uat_rounds")
