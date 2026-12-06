"""The newest doctor report of each worker, and the notice worker_doctor."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None

WORKERS = "workers"
COLUMNS = ("doctor_at", "doctor_high", "doctor_medium", "doctor_findings")
NOTICE = "worker_doctor"
NOTICE_KINDS_0097 = (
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
)
NOTICE_KINDS = (*NOTICE_KINDS_0097, NOTICE)

col = sa.column


def _check(values) -> None:
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    op.create_check_constraint("notifications_notice_kind_check", "notifications", col("notice_kind").in_(values))


def upgrade() -> None:
    op.add_column(WORKERS, sa.Column("doctor_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(WORKERS, sa.Column("doctor_high", sa.SmallInteger(), nullable=True))
    op.add_column(WORKERS, sa.Column("doctor_medium", sa.SmallInteger(), nullable=True))
    op.add_column(WORKERS, sa.Column("doctor_findings", postgresql.JSONB(), nullable=True))
    _check(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    _check(NOTICE_KINDS_0097)
    for name in reversed(COLUMNS):
        op.drop_column(WORKERS, name)
