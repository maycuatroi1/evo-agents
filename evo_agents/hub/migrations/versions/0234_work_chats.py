"""Work chats: one chat of kind work for each trace of an agent system with a hand-off."""

import sqlalchemy as sa
from alembic import op

revision = "0234"
down_revision = "0233"
branch_labels = None
depends_on = None

GROUP, DIRECT, SETTLE, WORK = "group", "direct", "settle", "work"

col = sa.column
COLUMNS = (
    ("system_traces", "work_chat_id", "chats"),
    ("chat_messages", "copied_from_id", "chat_messages"),
    ("decisions", "awaits_run_id", "runs"),
)


def _kinds(kinds) -> None:
    op.drop_constraint("chats_direct_check", "chats", type_="check")
    op.drop_constraint("chats_kind_check", "chats", type_="check")
    op.create_check_constraint("chats_kind_check", "chats", col("kind").in_(kinds))
    user, profile = col("direct_user_id"), col("direct_profile_id")
    pairs = [
        sa.and_(col("kind").in_([kind for kind in (GROUP, WORK) if kind in kinds]), user.is_(None), profile.is_(None)),
        sa.and_(col("kind") == DIRECT, user.is_not(None), profile.is_not(None)),
        sa.and_(col("kind") == SETTLE, user.is_(None), profile.is_not(None)),
    ]
    op.create_check_constraint("chats_direct_check", "chats", sa.or_(*pairs))


def upgrade() -> None:
    _kinds((GROUP, DIRECT, SETTLE, WORK))
    for table, column, target in COLUMNS:
        op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True))
        op.create_foreign_key(f"{table}_{column}_fkey", table, target, [column], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    for table, column, _ in COLUMNS:
        op.drop_constraint(f"{table}_{column}_fkey", table, type_="foreignkey")
        op.drop_column(table, column)
    chats = sa.table("chats", col("kind"))
    op.execute(chats.update().where(col("kind") == WORK).values(kind=GROUP))
    _kinds((GROUP, DIRECT, SETTLE))
