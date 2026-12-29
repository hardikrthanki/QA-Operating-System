"""Environment flag that marks a website as a test sandbox where PIOS may create QA-TEST records.

Allowlisting lets PIOS open a website. Writing test data is a separate, explicit decision: a run with a step that
writes data is refused unless this flag is on. Existing environments start with it off.

Revision ID: 0004_environment_test_writes
Revises: 0003_details_and_not_verified
Create Date: 2026-12-24
"""

import sqlalchemy as sa

from app.migration_helpers import add_column_if_missing

revision = "0004_environment_test_writes"
down_revision = "0003_details_and_not_verified"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing(
        "environments", sa.Column("allows_test_writes", sa.Boolean(), nullable=False, server_default=sa.false())
    )


def downgrade() -> None:
    pass
