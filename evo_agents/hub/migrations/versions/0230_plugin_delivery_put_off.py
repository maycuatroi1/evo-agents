"""The tries of a plugin delivery the plugin asked to put off: plugin_deliveries.put_off."""

import sqlalchemy as sa
from alembic import op

revision = "0230"
down_revision = "0229"
branch_labels = None
depends_on = None


col = sa.column


def upgrade() -> None:
    op.add_column("plugin_deliveries", sa.Column("put_off", sa.SmallInteger(), server_default="0", nullable=False))
    rule = sa.and_(col("put_off") >= 0, col("put_off") <= col("attempts"))
    op.create_check_constraint("plugin_deliveries_put_off_check", "plugin_deliveries", rule)


def downgrade() -> None:
    op.drop_column("plugin_deliveries", "put_off")
