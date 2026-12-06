"""A bridge of a group chat paused by a chat admin or a hub admin."""

import sqlalchemy as sa
from alembic import op

revision = "0287"
down_revision = "0286"
branch_labels = None
depends_on = None

TABLE = "chat_bridges"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("paused_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key("chat_bridges_paused_by_fkey", TABLE, "users", ["paused_by"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("chat_bridges_paused_by_fkey", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "paused_by")
    op.drop_column(TABLE, "paused_at")
