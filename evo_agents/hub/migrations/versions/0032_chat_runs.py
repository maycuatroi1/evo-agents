"""Chat runs: one turn of an agent mentioned in a group chat, and the budget of a chat."""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

KINDS_0031 = ("step", "plan", "review", "judge", "author")
KINDS = (*KINDS_0031, "chat")
RESUME_0031 = ("plan", "author")
RESUME = (*RESUME_0031, "chat")
MAX_HOPS = 3
DEFAULT_BUDGET_USD = 5
MAX_BUDGET_USD = 1000
CHAT_CHECKS = ("runs_chat_check", "runs_chat_message_check", "runs_hop_check")

col = sa.column


def _replace(name: str, rule) -> None:
    op.drop_constraint(name, "runs", type_="check")
    op.create_check_constraint(name, "runs", rule)


def _kind_checks(kinds, resume, *, chat: bool) -> None:
    _replace("runs_kind_check", col("kind").in_(kinds))
    on_no_plan = col("kind").in_(("review", "chat")) if chat else col("kind") == "review"
    _replace("runs_kind_plan_check", sa.or_(col("kind") == "author", on_no_plan == col("plan_id").is_(None)))
    repos = (col("kind") == "step") == col("repos").is_(None)
    _replace("runs_kind_repos_check", sa.or_(col("kind") == "chat", repos) if chat else repos)
    resumes = sa.and_(col("kind").in_(resume), col("resume_of_run_id") != col("id"))
    _replace("runs_resume_check", sa.or_(col("resume_of_run_id").is_(None), resumes))


def upgrade() -> None:
    _kind_checks(KINDS, RESUME, chat=True)
    op.add_column("runs", sa.Column("chat_id", sa.BigInteger(), nullable=True))
    op.add_column("runs", sa.Column("chat_message_id", sa.BigInteger(), nullable=True))
    op.add_column("runs", sa.Column("hop", sa.SmallInteger(), nullable=True))
    op.create_foreign_key("runs_chat_id_fkey", "runs", "chats", ["chat_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key(
        "runs_chat_message_id_fkey", "runs", "chat_messages", ["chat_message_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_check_constraint("runs_chat_check", "runs", (col("kind") == "chat") == col("chat_id").is_not(None))
    op.create_check_constraint(
        "runs_chat_message_check",
        "runs",
        sa.and_(
            col("chat_id").is_(None) == col("chat_message_id").is_(None),
            col("chat_id").is_(None) == col("hop").is_(None),
        ),
    )
    op.create_check_constraint("runs_hop_check", "runs", col("hop").between(1, MAX_HOPS))
    op.create_index("runs_chat_idx", "runs", ["chat_id", "queued_at"], postgresql_where=col("chat_id").is_not(None))
    op.add_column("chats", sa.Column("budget_usd", sa.Double(), server_default=str(DEFAULT_BUDGET_USD), nullable=False))
    op.create_check_constraint(
        "chats_budget_check", "chats", sa.and_(col("budget_usd") > 0, col("budget_usd") <= MAX_BUDGET_USD)
    )


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("attempt"), col("resume_of_run_id"))
    op.drop_constraint("chats_budget_check", "chats", type_="check")
    op.drop_column("chats", "budget_usd")
    # a chat run names the one before it and a retry names its attempt: undo the first, then delete the retries first
    op.execute(runs.update().where(runs.c.kind == "chat").values(resume_of_run_id=None))
    for attempt in (3, 2, 1):
        op.execute(runs.delete().where(runs.c.kind == "chat", runs.c.attempt == attempt))
    op.drop_index("runs_chat_idx", table_name="runs")
    for name in CHAT_CHECKS:
        op.drop_constraint(name, "runs", type_="check")
    op.drop_constraint("runs_chat_message_id_fkey", "runs", type_="foreignkey")
    op.drop_constraint("runs_chat_id_fkey", "runs", type_="foreignkey")
    for name in ("hop", "chat_message_id", "chat_id"):
        op.drop_column("runs", name)
    _kind_checks(KINDS_0031, RESUME_0031, chat=False)
