"""The notice opportunity_window: an open opportunity's window closes."""

import sqlalchemy as sa
from alembic import op

revision = "0144"
down_revision = "0143"
branch_labels = None
depends_on = None

NOTICE = "opportunity_window"
NOTICE_KINDS_0132 = (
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
)
NOTICE_KINDS = (*NOTICE_KINDS_0132, NOTICE)
CHECK = "notifications_notice_kind_check"

col = sa.column


def _check(kinds) -> None:
    op.drop_constraint(CHECK, "notifications", type_="check")
    op.create_check_constraint(CHECK, "notifications", col("notice_kind").in_(kinds))


def upgrade() -> None:
    _check(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    _check(NOTICE_KINDS_0132)
