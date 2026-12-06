"""A task run that asked a decision is parked and resumed: runs_resume_check lets a task run go on from another."""

import sqlalchemy as sa
from alembic import op

revision = "0299"
down_revision = "0298"
branch_labels = None
depends_on = None

RESUME_0277 = ("plan", "author", "chat", "step")
RESUME = (*RESUME_0277, "task")

col = sa.column


def _resume_check(kinds) -> None:
    op.drop_constraint("runs_resume_check", "runs", type_="check")
    resumes = sa.and_(col("kind").in_(kinds), col("resume_of_run_id") != col("id"))
    op.create_check_constraint("runs_resume_check", "runs", sa.or_(col("resume_of_run_id").is_(None), resumes))


def upgrade() -> None:
    _resume_check(RESUME)


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("resume_of_run_id"))
    op.execute(runs.update().where(col("kind") == "task").values(resume_of_run_id=None))
    _resume_check(RESUME_0277)
