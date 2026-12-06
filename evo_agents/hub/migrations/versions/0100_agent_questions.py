"""The questions core plugins ask their agent types: agent_questions, the run kind question, the event agent.answer."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None

TABLE = "agent_questions"
KINDS_0098 = (
    "step",
    "plan",
    "review",
    "judge",
    "author",
    "chat",
    "local",
    "task",
    "replay",
    "history",
    "release",
)
KINDS = (*KINDS_0098, "question")
ANY_PLAN = ("author", "local", "judge")
NO_PLAN_0098 = ("review", "chat", "task", "history", "release")
NO_PLAN = (*NO_PLAN_0098, "question")
ASKED_0098 = ("author", "task")
ASKED = (*ASKED_0098, "question")
ANY_REPOS_0098 = ("chat", "local", "task", "history")
ANY_REPOS = (*ANY_REPOS_0098, "question")
TYPED_0098 = ("task",)
TYPED = (*TYPED_0098, "question")
DELIVERY_KINDS_0098 = (
    "run.state",
    "chat.message",
    "plan.step",
    "notification",
    "task.result",
    "canvas.claim",
    "canvas.baseline",
    "signal.posted",
    "srs.version.approved",
    "tasks.status",
)
ANSWER_EVENT = "agent.answer"
DELIVERY_KINDS = (*DELIVERY_KINDS_0098, ANSWER_EVENT)
DELIVERY_STATES = ("pending", "delivered", "failed")
NAME_PATTERN = "^[a-z][a-z0-9_-]{0,62}$"
MAX_ERROR_CHARS = 2000
OUTCOMES = ("done", "failed", "cancelled", "refused")
MAX_LINE_CHARS = 200
LINE = "^[^\\x01-\\x1f\\x7f]+$"  # Postgres keeps no NUL
MAX_ANSWER_CHARS = 8000

col = sa.column


def _replace(table: str, name: str, rule) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, rule)


def _checks(kinds, no_plan, asked, any_repos, typed, delivery_kinds) -> None:
    kind = col("kind")
    _replace("runs", "runs_kind_check", kind.in_(kinds))
    _replace("runs", "runs_kind_plan_check", sa.or_(kind.in_(ANY_PLAN), kind.in_(no_plan) == col("plan_id").is_(None)))
    _replace("runs", "runs_author_request_check", kind.in_(asked) == col("request").is_not(None))
    _replace("runs", "runs_kind_repos_check", sa.or_(kind.in_(any_repos), (kind == "step") == col("repos").is_(None)))
    _replace("runs", "runs_task_check", kind.in_(typed) == col("agent_type_id").is_not(None))
    _replace(
        "plugin_deliveries",
        "plugin_deliveries_check",
        sa.and_(
            kind.in_(delivery_kinds),
            col("contribution").regexp_match(NAME_PATTERN),
            col("state").in_(DELIVERY_STATES),
            col("attempts") >= 0,
            sa.func.char_length(col("last_error")) <= MAX_ERROR_CHARS,
            (col("state") == "delivered") == col("delivered_at").is_not(None),
        ),
    )


def _key(column: str, target: str):
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete="CASCADE", name=f"{TABLE}_{column}_fkey")


def _line(name: str):
    return sa.and_(sa.func.char_length(col(name)) <= MAX_LINE_CHARS, col(name).regexp_match(LINE))


def upgrade() -> None:
    _checks(KINDS, NO_PLAN, ASKED, ANY_REPOS, TYPED, DELIVERY_KINDS)
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("plugin_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("agent_type_id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("ref", sa.Text(), nullable=False),
        sa.Column("asker", sa.Text(), nullable=False),
        sa.Column("cleared", postgresql.JSONB(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("label", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        _key("plugin_id", "plugins"),
        _key("project_id", "projects"),
        _key("agent_type_id", "project_agent_types"),
        _key("run_id", "runs"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("run_id", name=f"{TABLE}_run_id_key"),
        sa.UniqueConstraint("plugin_id", "project_id", "ref", name=f"{TABLE}_ref_key"),
        sa.CheckConstraint(
            sa.and_(
                _line("ref"),
                _line("asker"),
                sa.func.jsonb_typeof(col("cleared")) == "object",
                sa.or_(col("outcome").is_(None), col("outcome").in_(OUTCOMES)),
                sa.or_(col("answer").is_(None), col("outcome").is_not_distinct_from("done")),
                sa.func.char_length(col("answer")) <= MAX_ANSWER_CHARS,
                col("outcome").is_(None) == col("answered_at").is_(None),
            ),
            name=f"{TABLE}_check",
        ),
    )


def downgrade() -> None:
    deliveries = sa.table("plugin_deliveries", col("kind"))
    op.execute(deliveries.delete().where(deliveries.c.kind == ANSWER_EVENT))
    op.drop_table(TABLE)
    runs = sa.table("runs", col("kind"))
    op.execute(runs.delete().where(runs.c.kind == "question"))
    _checks(KINDS_0098, NO_PLAN_0098, ASKED_0098, ANY_REPOS_0098, TYPED_0098, DELIVERY_KINDS_0098)
