"""Initial Block 1 schema.

Revision ID: 0001_block1_schema
Revises:
"""
from alembic import op

from app import models  # noqa: F401
from app.db import Base

revision = "0001_block1_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    # Destructive downgrades are intentionally not provided for local user data.
    raise RuntimeError("Block 1 downgrade is disabled to protect project data")
