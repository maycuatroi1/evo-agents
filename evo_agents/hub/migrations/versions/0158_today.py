"""What Today keeps of a member, and the notice of their summary push."""

import sqlalchemy as sa
from alembic import op

revision = "0158"
down_revision = "0157"
branch_labels = None
depends_on = None

TABLE = "today_marks"
NOTICE = "today"
NOTICE_KINDS_0144 = (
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
    "merge_paused",
    "pm_daily",
    "pm_escalation",
    "run_outputs",
    "loop_paused",
    "goal_review",
    "loop_brief",
    "plugin_notice",
    "worker_doctor",
    "autonomy",
    "browser_needs_login",
    "curator_probe_report",
    "opportunity_window",
)
NOTICE_KINDS = (*NOTICE_KINDS_0144, NOTICE)
NAME = "^[a-z][a-z0-9]*_[a-z0-9_]+$"
CHECK = "notifications_notice_kind_check"

col = sa.column


def _check(kinds) -> None:
    op.drop_constraint(CHECK, "notifications", type_="check")
    kind = col("notice_kind")
    op.create_check_constraint(CHECK, "notifications", sa.or_(kind.in_(kinds), kind.regexp_match(NAME)))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("digest_on", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name=f"{TABLE}_user_id_fkey"),
        sa.PrimaryKeyConstraint("user_id", name=f"{TABLE}_pkey"),
    )
    _check(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    _check(NOTICE_KINDS_0144)
    op.drop_table(TABLE)
