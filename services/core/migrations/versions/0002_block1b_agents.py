"""Block 1B specialist agent tables and provenance columns.

Revision ID: 0002_block1b_agents
Revises: 0001_block1_schema
Create Date: 2026-12-21
"""

from alembic import op
import sqlalchemy as sa

from app.migration_helpers import add_column_if_missing, has_index, has_table


revision = "0002_block1b_agents"
down_revision = "0001_block1_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not has_table("agent_runs"):
        _create_agent_runs()
    if not has_index("agent_runs", "ix_agent_runs_project_created"):
        op.create_index("ix_agent_runs_project_created", "agent_runs", ["project_id", "created_at"])
    if not has_table("agent_findings"):
        _create_agent_findings()
    if not has_index("agent_findings", "ix_agent_findings_project_kind_status"):
        op.create_index("ix_agent_findings_project_kind_status", "agent_findings", ["project_id", "kind", "approval_status"])
    if not has_index("agent_findings", "ix_agent_findings_dedupe_hash"):
        op.create_index("ix_agent_findings_dedupe_hash", "agent_findings", ["dedupe_hash"])
    for table in ("requirements", "business_rules", "test_cases"):
        add_column_if_missing(table, sa.Column("prompt_version", sa.String(64), nullable=True))
        add_column_if_missing(table, sa.Column("model_version", sa.String(120), nullable=True))
        add_column_if_missing(table, sa.Column("provider", sa.String(64), nullable=True))
        add_column_if_missing(table, sa.Column("agent_run_id", sa.String(36), nullable=True))
    add_column_if_missing("test_cases", sa.Column("source_ref", sa.Text(), nullable=True))


def _create_agent_runs() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("source_registry.id", ondelete="SET NULL"), nullable=True),
        sa.Column("agent_name", sa.String(64), nullable=False),
        sa.Column("unit_ref", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model_version", sa.String(120), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("items_proposed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_rejected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gate_errors_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("input_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("raw_ref", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def _create_agent_findings() -> None:
    op.create_table(
        "agent_findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("source_registry.id", ondelete="SET NULL"), nullable=True),
        sa.Column("agent_run_id", sa.String(36), sa.ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("provenance", sa.String(32), nullable=False, server_default="ai_suggested"),
        sa.Column("approval_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("model_version", sa.String(120), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("dedupe_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("test_cases", "source_ref")
    for table in ("test_cases", "business_rules", "requirements"):
        for col in ("agent_run_id", "provider", "model_version", "prompt_version"):
            op.drop_column(table, col)
    op.drop_index("ix_agent_findings_dedupe_hash", table_name="agent_findings")
    op.drop_index("ix_agent_findings_project_kind_status", table_name="agent_findings")
    op.drop_table("agent_findings")
    op.drop_index("ix_agent_runs_project_created", table_name="agent_runs")
    op.drop_table("agent_runs")
