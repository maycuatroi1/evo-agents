"""The chat of an author run: it waits for its owner's reply, is parked and resumed, and its owner ends it."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

NOTICE_KINDS_0021 = (
    "push_default_branch",
    "merge_default_branch",
    "plan_finished",
    "run_failed",
    "curator_brief",
    "curator_paused",
)
NOTICE_KINDS = (*NOTICE_KINDS_0021, "author_waiting")
RESUME_KINDS = ("plan", "author")

col = sa.column


def _notice_kinds(kinds) -> None:
    op.create_check_constraint("notifications_notice_kind_check", "notifications", col("notice_kind").in_(kinds))


def _resume_check(resumes) -> None:
    op.create_check_constraint(
        "runs_resume_check",
        "runs",
        sa.or_(col("resume_of_run_id").is_(None), sa.and_(resumes, col("resume_of_run_id") != col("id"))),
    )


def upgrade() -> None:
    op.drop_constraint("runs_resume_check", "runs", type_="check")
    _resume_check(col("kind").in_(RESUME_KINDS))
    op.add_column("runs", sa.Column("finish_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "runs_finish_check", "runs", sa.or_(col("finish_requested_at").is_(None), col("kind") == "author")
    )
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    _notice_kinds(NOTICE_KINDS)


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    runs = sa.table("runs", col("kind"), col("resume_of_run_id"))
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    op.execute(notifications.delete().where(notifications.c.notice_kind == "author_waiting"))
    _notice_kinds(NOTICE_KINDS_0021)
    op.drop_constraint("runs_finish_check", "runs", type_="check")
    op.drop_column("runs", "finish_requested_at")
    op.drop_constraint("runs_resume_check", "runs", type_="check")
    op.execute(runs.update().where(runs.c.kind == "author").values(resume_of_run_id=None))
    _resume_check(col("kind") == "plan")
