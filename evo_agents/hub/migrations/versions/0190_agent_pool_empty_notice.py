"""When the hub told the admins that an agent's pool has no node ready."""

import sqlalchemy as sa
from alembic import op

revision = "0190"
down_revision = "0189"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_pools", sa.Column("empty_notified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_pools", "empty_notified_at")
