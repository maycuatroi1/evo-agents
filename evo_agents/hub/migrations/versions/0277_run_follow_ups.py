"""A follow-up of a finished run: runs.follow_up, and a step run that goes on from an earlier one."""

import sqlalchemy as sa
from alembic import op

revision = "0277"
down_revision = "0276"
branch_labels = None
depends_on = None

RESUME_0032 = ("plan", "author", "chat")
RESUME = (*RESUME_0032, "step")
FOLLOW_UPS = ("reopened", "fresh")

col = sa.column


def _resume_check(kinds) -> None:
    op.drop_constraint("runs_resume_check", "runs", type_="check")
    resumes = sa.and_(col("kind").in_(kinds), col("resume_of_run_id") != col("id"))
    op.create_check_constraint("runs_resume_check", "runs", sa.or_(col("resume_of_run_id").is_(None), resumes))


def upgrade() -> None:
    _resume_check(RESUME)
    op.add_column("runs", sa.Column("follow_up", sa.Text(), nullable=True))
    op.create_check_constraint("runs_follow_up_check", "runs", col("follow_up").in_(FOLLOW_UPS))
    op.create_index("runs_follow_up_idx", "runs", ["resume_of_run_id"], postgresql_where=col("follow_up").is_not(None))


def downgrade() -> None:
    op.drop_index("runs_follow_up_idx", table_name="runs")
    op.drop_constraint("runs_follow_up_check", "runs", type_="check")
    op.drop_column("runs", "follow_up")
    runs = sa.table("runs", col("kind"), col("resume_of_run_id"))
    op.execute(runs.update().where(col("kind") == "step").values(resume_of_run_id=None))
    _resume_check(RESUME_0032)
