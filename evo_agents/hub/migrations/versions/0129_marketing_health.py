"""The health check of a channel account of the core plugin marketing: a read of the platform with the account's
credential, or of its login session, that posts nothing."""

import sqlalchemy as sa
from alembic import op

revision = "0129"
down_revision = "0128"
branch_labels = None
depends_on = None

HEALTH_STATES = ("unknown", "ok", "failing", "n/a")

col = sa.column


def upgrade() -> None:
    op.add_column("marketing_channels", sa.Column("health", sa.Text(), server_default="unknown", nullable=False))
    op.add_column("marketing_channels", sa.Column("health_reason", sa.Text(), nullable=True))
    op.add_column("marketing_channels", sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "marketing_channels_health_check", "marketing_channels", col("health").in_(HEALTH_STATES)
    )


def downgrade() -> None:
    op.drop_constraint("marketing_channels_health_check", "marketing_channels", type_="check")
    op.drop_column("marketing_channels", "health_checked_at")
    op.drop_column("marketing_channels", "health_reason")
    op.drop_column("marketing_channels", "health")
