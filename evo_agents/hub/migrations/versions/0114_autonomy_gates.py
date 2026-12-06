"""The gates of autonomy: the decision and notice of a gate, and the environment label of a secret."""

import sqlalchemy as sa
from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None

KIND = "autonomy"
CATEGORIES_0095 = (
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
    "loop",
)
CATEGORIES = (*CATEGORIES_0095, KIND)
NOTICE_KINDS_0108 = (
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
)
NOTICE_KINDS = (*NOTICE_KINDS_0108, KIND)
ENVIRONMENTS = ("test",)

col = sa.column


def _check(table: str, name: str, column: str, values) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, col(column).in_(values))


def upgrade() -> None:
    op.add_column("secrets", sa.Column("environment", sa.Text(), nullable=True))
    op.create_check_constraint("secrets_environment_check", "secrets", col("environment").in_(ENVIRONMENTS))
    _check("decisions", "decisions_category_check", "category", CATEGORIES)
    _check("notifications", "notifications_notice_kind_check", "notice_kind", NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    decisions = sa.table("decisions", col("category"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == KIND))
    op.execute(decisions.delete().where(decisions.c.category == KIND))
    _check("notifications", "notifications_notice_kind_check", "notice_kind", NOTICE_KINDS_0108)
    _check("decisions", "decisions_category_check", "category", CATEGORIES_0095)
    op.drop_constraint("secrets_environment_check", "secrets", type_="check")
    op.drop_column("secrets", "environment")
