"""A run of any kind may be asked to finish: the owner's answer with an option that ends the run.

Revision ID: 0302
Revises: 0301
Create Date: 2026-12-05

``runs.finish_requested_at`` was the owner's end of the chat of an author run, or the Save of a login session, and
``runs_finish_check`` (0022, 0120) kept it NULL for every other kind. A decision's option may now end the run
(``ends_run``, ``evo-agents worker ask --end-option``): the answer sets it on a plan, task or chat run too, so the next
heartbeat says ``finish`` and the worker ends the run done once its agent's turn is over, rather than send the agent
back to the steps of its plan (hub runs #17514, #17527). The check is dropped. An api of 0301 never sets the
column for another kind, so the change only widens.

The names below are copies of the run kinds as 0120 left them, never imports, so a later change to them takes a new
revision. Going back clears the column on the runs of the other kinds and puts the check of 0120 back.
"""

import sqlalchemy as sa
from alembic import op

revision = "0302"
down_revision = "0301"
branch_labels = None
depends_on = None

FINISH_KINDS_0120 = ("author", "browser")  # runs_finish_check as 0120 set it

col = sa.column


def upgrade() -> None:
    op.drop_constraint("runs_finish_check", "runs", type_="check")


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("finish_requested_at"))
    op.execute(
        runs.update()
        .where(runs.c.finish_requested_at.is_not(None), runs.c.kind.not_in(FINISH_KINDS_0120))
        .values(finish_requested_at=None)
    )
    rule = sa.or_(col("finish_requested_at").is_(None), col("kind").in_(FINISH_KINDS_0120))
    op.create_check_constraint("runs_finish_check", "runs", rule)
