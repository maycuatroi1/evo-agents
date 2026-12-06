"""A Telegram chat lives as long as the web session that linked it, and a brief outlives its notification."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

BRIEF_FKEY = "curator_briefs_notification_id_fkey"


def upgrade() -> None:
    op.add_column("notification_channels", sa.Column("token_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "notification_channels_token_id_fkey",
        "notification_channels",
        "tokens",
        ["token_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("notification_channels_token_idx", "notification_channels", ["token_id"])

    op.add_column("telegram_links", sa.Column("token_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "telegram_links_token_id_fkey", "telegram_links", "tokens", ["token_id"], ["id"], ondelete="CASCADE"
    )

    op.drop_constraint(BRIEF_FKEY, "curator_briefs", type_="foreignkey")
    op.create_foreign_key(
        BRIEF_FKEY, "curator_briefs", "notifications", ["notification_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(BRIEF_FKEY, "curator_briefs", type_="foreignkey")
    op.create_foreign_key(BRIEF_FKEY, "curator_briefs", "notifications", ["notification_id"], ["id"])

    op.drop_constraint("telegram_links_token_id_fkey", "telegram_links", type_="foreignkey")
    op.drop_column("telegram_links", "token_id")

    op.drop_index("notification_channels_token_idx", table_name="notification_channels")
    op.drop_constraint("notification_channels_token_id_fkey", "notification_channels", type_="foreignkey")
    op.drop_column("notification_channels", "token_id")
