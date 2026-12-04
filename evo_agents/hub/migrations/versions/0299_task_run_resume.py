"""A task run that asked a decision is parked and resumed: runs_resume_check lets a task run go on from another.

Revision ID: 0299
Revises: 0298
Create Date: 2026-12-04

The agent of a task run asks its owner decisions (``evo_agents.hub.runs.RESUME_KINDS``) when its task tells it to; a
turn that ends with one open leaves the run waiting, the hub parks it, and the answer queues the run that resumes it,
which names it in resume_of_run_id as a resumed plan run does. runs_resume_check, which let a plan, author, chat or step
run go on from another, now lets a task run do it too. The lists below are copies, never imports, so a later change
to them takes a new revision. The check only widens: every row of the schema before takes it, and so does the api of
the revision before.

Going back clears resume_of_run_id of the task runs and puts the check of 0277 back.
"""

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
