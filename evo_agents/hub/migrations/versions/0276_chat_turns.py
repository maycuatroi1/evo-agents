"""The turn of a chat run under its messages: chat_messages.turn_run_id and an index of the messages by run.

Revision ID: 0276
Revises: 0274
Create Date: 2026-11-30

Plan hub-ideas-from-orca, step 3: a chat thread shows each agent's turn (``chats.service.turns``). The hub's message
that says a chat run failed, was lost or was stopped names that run in ``turn_run_id``: bridges carry it as before,
and the web draws the run's turn line in its place. The messages page reads the last message each run wrote in the
chat, which carries the run's diffstat, by ``chat_messages_run_idx`` (run_id, id), so a long thread costs one index
probe per run instead of a scan of the chat. Both are nullable with no default: adding them rewrites no row, and the
hub's messages written before keep reading as plain messages.

Going back drops the index and the column.
"""

import sqlalchemy as sa
from alembic import op

revision = "0276"
down_revision = "0274"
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
