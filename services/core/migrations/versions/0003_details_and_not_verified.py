"""Test case details column (previously added at start-up) and the NOT_VERIFIED run result.

Live runs whose only open items were checks without a defined expected result used to be stored as
BLOCKED. They are now NOT_VERIFIED, so they are no longer mixed up with runs that could not start.

Revision ID: 0003_details_and_not_verified
Revises: 0002_block1b_agents
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

from app.migration_helpers import add_column_if_missing

revision = "0003_details_and_not_verified"
down_revision = "0002_block1b_agents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing("test_cases", sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"))
    op.execute(
        "UPDATE executions SET status = 'NOT_VERIFIED' "
        "WHERE status = 'BLOCKED' AND db_check_result = 'live_run' "
        "AND logs LIKE '%Checks that need a defined expectation%' "
        "AND logs NOT LIKE '%) — FAIL%' AND logs NOT LIKE '%) — BLOCKED%'"
    )


def downgrade() -> None:
    op.execute("UPDATE executions SET status = 'BLOCKED' WHERE status = 'NOT_VERIFIED'")
