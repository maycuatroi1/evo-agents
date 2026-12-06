"""The notice run_outputs of the files a run's agent sent, and the notices members turned off."""

import sqlalchemy as sa
from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None

NOTICE_KINDS_0086 = (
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
)
NOTICE = "run_outputs"
NOTICE_KINDS = (*NOTICE_KINDS_0086, NOTICE)
MUTABLE_NOTICE_KINDS = (NOTICE,)

col = sa.column


def _notice_kinds(kinds) -> None:
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    op.create_check_constraint("notifications_notice_kind_check", "notifications", col("notice_kind").in_(kinds))


def upgrade() -> None:
    op.create_table(
        "notification_mutes",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("notice_kind", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="notification_mutes_user_id_fkey"),
        sa.PrimaryKeyConstraint("user_id", "notice_kind", name="notification_mutes_pkey"),
        sa.CheckConstraint(col("notice_kind").in_(MUTABLE_NOTICE_KINDS), name="notification_mutes_check"),
    )
    _notice_kinds(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    _notice_kinds(NOTICE_KINDS_0086)
    op.drop_table("notification_mutes")
