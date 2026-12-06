"""Channels a hub admin links: notification_channels.linked_by."""

import sqlalchemy as sa
from alembic import op

revision = "0268"
down_revision = "0267"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notification_channels", sa.Column("linked_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "notification_channels_linked_by_fkey",
        "notification_channels",
        "users",
        ["linked_by"],
        ["id"],
        ondelete="SET NULL",
    )
    rule = sa.or_(sa.column("linked_by").is_(None), sa.column("token_id").is_(None))
    op.create_check_constraint("notification_channels_linked_by_check", "notification_channels", rule)


def downgrade() -> None:
    op.drop_constraint("notification_channels_linked_by_check", "notification_channels", type_="check")
    op.drop_constraint("notification_channels_linked_by_fkey", "notification_channels", type_="foreignkey")
    op.drop_column("notification_channels", "linked_by")
