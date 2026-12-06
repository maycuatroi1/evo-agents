"""The breaker of each repo of the hub's merge queue, and its notice merge_paused."""

import sqlalchemy as sa
from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None

NOTICE_KINDS_0077 = (
    "push_default_branch",
    "merge_default_branch",
    "plan_finished",
    "run_failed",
    "curator_brief",
    "curator_paused",
    "author_waiting",
    "chat_mention",
    "chat_added",
    "plugin_disabled",
    "builder_proposal",
    "release",
    "canvas_baseline",
)
NOTICE = "merge_paused"
NOTICE_KINDS = (*NOTICE_KINDS_0077, NOTICE)
STATES = ("armed", "tripped")
CAUSES = (
    "uat_check",
    "prod_check",
    "rollback",
    "revert",
    "target_red",
    "reverts_in_a_row",
    "revert_rate",
    "judge_misses",
)
MAX_REASON_CHARS = 2000

col = sa.column


def _notice_kinds(kinds) -> None:
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    op.create_check_constraint("notifications_notice_kind_check", "notifications", col("notice_kind").in_(kinds))


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    state = col("state")
    op.create_table(
        "merge_breakers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default="armed", nullable=False),
        sa.Column("cause", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _when("tripped_at"),
        sa.Column("trips", sa.Integer(), server_default="0", nullable=False),
        sa.Column("resumed_by", sa.BigInteger(), nullable=True),
        _when("resumed_at"),
        _when("red_since"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="merge_breakers_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["resumed_by"], ["users.id"], ondelete="SET NULL", name="merge_breakers_resumed_by_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="merge_breakers_pkey"),
        sa.UniqueConstraint("project_id", "repo", name="merge_breakers_project_id_repo_key"),
        sa.CheckConstraint(
            sa.and_(
                state.in_(STATES),
                col("cause").in_(CAUSES),
                sa.func.char_length(col("reason")).between(1, MAX_REASON_CHARS),
                col("trips") >= 0,
                sa.or_(
                    state != "tripped",
                    sa.and_(col("cause").is_not(None), col("reason").is_not(None), col("tripped_at").is_not(None)),
                ),
            ),
            name="merge_breakers_check",
        ),
    )
    _notice_kinds(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    _notice_kinds(NOTICE_KINDS_0077)
    queue = sa.table("merge_queue", col("state"), col("reason"))
    op.execute(queue.update().values(state="ready", reason=None).where(queue.c.state == "paused"))
    op.drop_table("merge_breakers")
