"""The turn of a chat run under its messages: chat_messages.turn_run_id and an index of the messages by run."""

import sqlalchemy as sa
from alembic import op

revision = "0276"
down_revision = "0275"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("turn_run_id", sa.BigInteger()))
    op.create_foreign_key(
        "chat_messages_turn_run_id_fkey", "chat_messages", "runs", ["turn_run_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(
        "chat_messages_run_idx",
        "chat_messages",
        ["run_id", "id"],
        postgresql_where=sa.column("run_id").is_not(None),
    )


def downgrade() -> None:
    op.drop_index("chat_messages_run_idx", table_name="chat_messages")
    op.drop_constraint("chat_messages_turn_run_id_fkey", "chat_messages", type_="foreignkey")
    op.drop_column("chat_messages", "turn_run_id")
