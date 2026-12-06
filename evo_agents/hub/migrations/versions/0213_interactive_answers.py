"""Interactive answers in chats: run_outputs.interactive and chat_messages.from_output_id."""

import sqlalchemy as sa
from alembic import op

revision = "0213"
down_revision = "0212"
branch_labels = None
depends_on = None

VIA_0070 = ("login", "handle", "project", "thread", "direct", "settle")
VIA = (*VIA_0070, "answer")

col = sa.column


def _create_via(values) -> None:
    rule = sa.or_(col("via").is_(None), col("via").in_(values))
    op.create_check_constraint("chat_mentions_via_check", "chat_mentions", rule)


def upgrade() -> None:
    op.add_column("run_outputs", sa.Column("interactive", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("chat_messages", sa.Column("from_output_id", sa.BigInteger()))
    op.create_foreign_key(
        "chat_messages_from_output_id_fkey",
        "chat_messages",
        "run_outputs",
        ["from_output_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "chat_messages_from_answer_idx",
        "chat_messages",
        ["author_user_id", "created_at"],
        postgresql_where=col("from_output_id").is_not(None),
    )
    op.drop_constraint("chat_mentions_via_check", "chat_mentions", type_="check")
    _create_via(VIA)


def downgrade() -> None:
    op.drop_constraint("chat_mentions_via_check", "chat_mentions", type_="check")
    mentions = sa.table("chat_mentions", col("via"))
    op.execute(sa.update(mentions).where(mentions.c.via == "answer").values(via="thread"))
    _create_via(VIA_0070)
    op.drop_index("chat_messages_from_answer_idx", table_name="chat_messages")
    op.drop_constraint("chat_messages_from_output_id_fkey", "chat_messages", type_="foreignkey")
    op.drop_column("chat_messages", "from_output_id")
    op.drop_column("run_outputs", "interactive")
