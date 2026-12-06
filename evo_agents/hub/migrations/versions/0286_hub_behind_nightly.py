"""Whether the hub runs behind the tag nightly, and the notice its hub admins get after 24 hours of it."""

import sqlalchemy as sa
from alembic import op

revision = "0286"
down_revision = "0285"
branch_labels = None
depends_on = None

TABLE = "hub_nightly"
NOTICE = "hub_behind"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("version", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("behind_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("behind_told_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    notifications = sa.table("notifications", sa.column("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    op.drop_column(TABLE, "behind_told_at")
    op.drop_column(TABLE, "behind_since")
    op.drop_column(TABLE, "version")
