"""Core plugins add kinds of notification: notifications.notice_kind takes the hub's kinds and any name of a
plugin's."""

import sqlalchemy as sa
from alembic import op

revision = "0153"
down_revision = "0152"
branch_labels = None
depends_on = None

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
NAME = "^[a-z][a-z0-9]*_[a-z0-9_]+$"
CHECK = "notifications_notice_kind_check"
col = sa.column


def upgrade() -> None:
    op.drop_constraint(CHECK, "notifications", type_="check")
    kind = col("notice_kind")
    op.create_check_constraint(CHECK, "notifications", sa.or_(kind.in_(NOTICE_KINDS_0144), kind.regexp_match(NAME)))


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    kind = notifications.c.notice_kind
    op.execute(notifications.delete().where(kind.is_not(None), kind.not_in(NOTICE_KINDS_0144)))
    op.drop_constraint(CHECK, "notifications", type_="check")
    op.create_check_constraint(CHECK, "notifications", col("notice_kind").in_(NOTICE_KINDS_0144))
