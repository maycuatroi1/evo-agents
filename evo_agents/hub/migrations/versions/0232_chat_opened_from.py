"""The thread of a direct chat a group chat was opened from: chats.opened_from_message_id."""

import sqlalchemy as sa
from alembic import op

revision = "0232"
down_revision = "0231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chats", sa.Column("opened_from_message_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "chats_opened_from_message_id_fkey",
        "chats",
        "chat_messages",
        ["opened_from_message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "chats_opened_from_key",
        "chats",
        ["opened_from_message_id"],
        unique=True,
        postgresql_where=sa.text("opened_from_message_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("chats_opened_from_key", table_name="chats")
    op.drop_constraint("chats_opened_from_message_id_fkey", "chats", type_="foreignkey")
    op.drop_column("chats", "opened_from_message_id")
