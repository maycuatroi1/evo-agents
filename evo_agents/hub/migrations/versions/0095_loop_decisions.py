"""The decision the Loop asks a person, and its notice loop_paused."""

import sqlalchemy as sa
from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None

CATEGORIES_0094 = (
    "deploy",
    "delete_data",
    "live_migration",
    "external_send",
    "spend_money",
    "architecture",
    "scope",
    "question",
    "triage",
    "release",
)
CATEGORY = "loop"
CATEGORIES = (*CATEGORIES_0094, CATEGORY)
NOTICE_KINDS_0094 = (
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
)
NOTICE = "loop_paused"
NOTICE_KINDS = (*NOTICE_KINDS_0094, NOTICE)

col = sa.column


def _check(table: str, name: str, column: str, values) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, col(column).in_(values))


def upgrade() -> None:
    _check("decisions", "decisions_category_check", "category", CATEGORIES)
    _check("notifications", "notifications_notice_kind_check", "notice_kind", NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    decisions = sa.table("decisions", col("category"))
    op.execute(decisions.delete().where(decisions.c.category == CATEGORY))
    _check("notifications", "notifications_notice_kind_check", "notice_kind", NOTICE_KINDS_0094)
    _check("decisions", "decisions_category_check", "category", CATEGORIES_0094)
