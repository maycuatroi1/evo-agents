"""The last minute the plugins' jobs were queued for."""

import sqlalchemy as sa
from alembic import op

revision = "0204"
down_revision = "0203"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_cron",
        sa.Column("id", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("fired_through", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="plugin_cron_pkey"),
        sa.CheckConstraint(sa.column("id") == 1, name="plugin_cron_id_check"),
    )


def downgrade() -> None:
    op.drop_table("plugin_cron")
