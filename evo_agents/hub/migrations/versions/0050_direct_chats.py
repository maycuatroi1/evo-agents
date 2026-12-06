"""Direct chats: a chat of one person and one agent, which that person opens with the agent's handle."""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

GROUP, DIRECT = "group", "direct"
VIA_0031 = ("login", "handle", "project", "thread")
VIA = (*VIA_0031, DIRECT)

col = sa.column


def _via(values) -> None:
    op.drop_constraint("chat_mentions_via_check", "chat_mentions", type_="check")
    rule = sa.or_(col("via").is_(None), col("via").in_(values))
    op.create_check_constraint("chat_mentions_via_check", "chat_mentions", rule)


def upgrade() -> None:
    op.add_column("chats", sa.Column("kind", sa.Text(), server_default=GROUP, nullable=False))
    op.add_column("chats", sa.Column("direct_user_id", sa.BigInteger(), nullable=True))
    op.add_column("chats", sa.Column("direct_profile_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint("chats_kind_check", "chats", col("kind").in_((GROUP, DIRECT)))
    pair = sa.or_(
        sa.and_(col("kind") == GROUP, col("direct_user_id").is_(None), col("direct_profile_id").is_(None)),
        sa.and_(col("kind") == DIRECT, col("direct_user_id").is_not(None), col("direct_profile_id").is_not(None)),
    )
    op.create_check_constraint("chats_direct_check", "chats", pair)
    op.create_foreign_key(
        "chats_direct_user_id_fkey", "chats", "users", ["direct_user_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_foreign_key(
        "chats_direct_profile_id_fkey", "chats", "agent_profiles", ["direct_profile_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_unique_constraint("chats_direct_key", "chats", ["direct_user_id", "direct_profile_id"])
    _via(VIA)


def downgrade() -> None:
    mentions = sa.table("chat_mentions", col("via"))
    op.execute(sa.update(mentions).where(mentions.c.via == DIRECT).values(via="thread"))
    _via(VIA_0031)
    op.drop_constraint("chats_direct_key", "chats", type_="unique")
    op.drop_constraint("chats_direct_profile_id_fkey", "chats", type_="foreignkey")
    op.drop_constraint("chats_direct_user_id_fkey", "chats", type_="foreignkey")
    op.drop_constraint("chats_direct_check", "chats", type_="check")
    op.drop_constraint("chats_kind_check", "chats", type_="check")
    op.drop_column("chats", "direct_profile_id")
    op.drop_column("chats", "direct_user_id")
    op.drop_column("chats", "kind")
