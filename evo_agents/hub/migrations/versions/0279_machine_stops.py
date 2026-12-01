"""The stops of machines, and the notice machine_stopped a member may turn off.

Revision ID: 0279
Revises: 0278
Create Date: 2026-12-01

Plan worker-machine-health, step 3. The names below are copies of ``evo_agents.hub.runs`` as of this revision, never
imports, so a later change to them takes a new revision.

machine_stops holds one row a machine and owner while the machine takes no run (disk low, offline past 15 minutes,
held back for want of memory for 10), opened when the job hub.machine_notices sent its owner the notice
machine_stopped and deleted when the stop ends, so the next stop is told again
(``evo_agents.hub.server.workers.service.machine_notices``). The table starts empty: the first pass after the deploy
tells each owner of the machines stopped then.

notification_mutes takes machine_stopped beside run_outputs. notifications.notice_kind takes it already: it has a
``_`` and so passes the check of 0153 as a name of a core plugin's kind.

Going back deletes the mutes of the kind, puts the check of 0090 back and drops the table.
"""

import sqlalchemy as sa
from alembic import op

revision = "0279"
down_revision = "0278"
branch_labels = None
depends_on = None

TABLE = "machine_stops"
NOTICE = "machine_stopped"  # evo_agents.hub.runs.MACHINE_STOPPED_NOTICE
MUTABLE_0090 = ("run_outputs",)  # evo_agents.hub.runs.MUTABLE_NOTICE_KINDS as 0090 set it
CHECK = "notification_mutes_check"

col = sa.column


def _check(kinds) -> None:
    op.drop_constraint(CHECK, "notification_mutes", type_="check")
    op.create_check_constraint(CHECK, "notification_mutes", col("notice_kind").in_(kinds))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("machine", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name=f"{TABLE}_owner_id_fkey"),
        sa.PrimaryKeyConstraint("machine", "owner_id", name=f"{TABLE}_pkey"),
    )
    _check((*MUTABLE_0090, NOTICE))


def downgrade() -> None:
    mutes = sa.table("notification_mutes", col("notice_kind"))
    op.execute(mutes.delete().where(mutes.c.notice_kind == NOTICE))
    _check(MUTABLE_0090)
    op.drop_table(TABLE)
