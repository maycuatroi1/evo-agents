"""A follow-up of a finished run: runs.follow_up, and a step run that goes on from an earlier one.

Revision ID: 0277
Revises: 0276
Create Date: 2026-11-30

Plan hub-ideas-from-orca, step 5: a message sent to a plan, step or author run that ended done or failed queues a run
that goes on from it (``evo_agents.hub.server.runs.service.follow_ups``). The new run names the old one in
resume_of_run_id, as a resumed parked run does, and says in follow_up how it goes on: 'reopened', pinned to the old
run's worker to go on in its session and worktrees, or 'fresh', on any fitting worker with the old run's summary and
evidence. runs_resume_check, which let a plan, author or chat run go on from another, now lets a step run do it too.
follow_up is nullable with no default: adding it rewrites no row, and every run before reads as no follow-up.
runs_follow_up_idx finds the follow-ups of a run, which the run's view names (follow_up_run_id), by one index probe.

Going back clears resume_of_run_id of the step runs, drops the index, the column and its check, and puts the check of 0032 back.
"""

import sqlalchemy as sa
from alembic import op

revision = "0277"
down_revision = "0276"
branch_labels = None
depends_on = None

RESUME_0032 = ("plan", "author", "chat")
RESUME = (*RESUME_0032, "step")
FOLLOW_UPS = ("reopened", "fresh")  # evo_agents.hub.runs.FOLLOW_UPS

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
