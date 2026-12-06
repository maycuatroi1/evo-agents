"""When the event bus last carried a plugin delivery: plugin_deliveries.published_at."""

import sqlalchemy as sa
from alembic import op

revision = "0231"
down_revision = "0230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plugin_deliveries", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("plugin_deliveries", "published_at")
