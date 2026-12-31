"""UAT Testing rounds and their checks.

Revision ID: 0007_uat_testing
Revises: 0006_uat_rounds
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

from app.migration_helpers import has_index, has_table

revision = "0007_uat_testing"
down_revision = "0006_uat_rounds"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not has_table("uat_test_rounds"):
        op.create_table(
            "uat_test_rounds",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("environment_id", sa.String(36), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("settings_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("state_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("published_round_id", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not has_index("uat_test_rounds", "ix_uat_test_rounds_project_id"):
        op.create_index("ix_uat_test_rounds_project_id", "uat_test_rounds", ["project_id"])
    if not has_table("uat_test_checks"):
        op.create_table(
            "uat_test_checks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("round_id", sa.String(36), sa.ForeignKey("uat_test_rounds.id", ondelete="CASCADE"), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ref", sa.String(40), nullable=False),
            sa.Column("definition_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("approval_status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("approved_fingerprint", sa.String(64), nullable=True),
            sa.Column("run_status", sa.String(20), nullable=False, server_default="not_run"),
            sa.Column("run_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("review_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not has_index("uat_test_checks", "ix_uat_test_checks_project_id"):
        op.create_index("ix_uat_test_checks_project_id", "uat_test_checks", ["project_id"])
    if not has_index("uat_test_checks", "ix_uat_test_checks_round_id"):
        op.create_index("ix_uat_test_checks_round_id", "uat_test_checks", ["round_id"])


def downgrade() -> None:
    op.drop_index("ix_uat_test_checks_round_id", table_name="uat_test_checks")
    op.drop_index("ix_uat_test_checks_project_id", table_name="uat_test_checks")
    op.drop_table("uat_test_checks")
    op.drop_index("ix_uat_test_rounds_project_id", table_name="uat_test_rounds")
    op.drop_table("uat_test_rounds")
