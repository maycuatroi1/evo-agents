"""machine_stops.healthy_since: when a stopped machine began taking runs again.

Revision ID: 0307 (revises 0306)."""

import sqlalchemy as sa
from alembic import op

revision = "0307"
down_revision = "0306"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("machine_stops", sa.Column("healthy_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("machine_stops", "healthy_since")
