"""plugins.limited_to: the projects a hub admin shows a plugin of the store to; null: every project.

Revision ID: 0309 (revises 0308)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0309"
down_revision = "0308"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plugins", sa.Column("limited_to", ARRAY(sa.BigInteger()), nullable=True))


def downgrade() -> None:
    op.drop_column("plugins", "limited_to")
