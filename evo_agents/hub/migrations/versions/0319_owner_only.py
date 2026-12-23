"""Limit a member's model credential to runs under that member's identity."""

import sqlalchemy as sa
from alembic import op

revision = "0319"
down_revision = "0318"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("secrets", sa.Column("owner_only", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("secrets", "owner_only")
