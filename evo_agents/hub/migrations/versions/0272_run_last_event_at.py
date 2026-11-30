"""When a run last wrote an event: runs.last_event_at.

Revision ID: 0272
Revises: 0271
Create Date: 2026-11-30

Plan hub-ideas-from-orca, step 2: the web shows a running run that has said nothing for a while as "No event for
34m", and ``evo-agents hub inbox``, the waits of a decision and the triage of a stale run read the same time. Each of
them read max(run_events.at) of the run, one subquery per run, and the inbox one request per run. The column is
written by the UPDATE that already counts a batch of events on the run (``add_events``), so storing events costs no
statement more. It is nullable with no default, so adding it rewrites no row; the runs still active take the time of
their last event, so that none of them looks silent since it started, and a run that ended keeps it null.

Going back drops the column.
"""

import sqlalchemy as sa
from alembic import op

revision = "0272"
down_revision = "0271"
branch_labels = None
depends_on = None

ACTIVE = ("queued", "leased", "running", "interactive", "verifying", "waiting", "review", "parked")


def upgrade() -> None:
    op.add_column("runs", sa.Column("last_event_at", sa.DateTime(timezone=True)))
    runs = sa.table("runs", sa.column("id"), sa.column("state"), sa.column("last_event_at"))
    events = sa.table("run_events", sa.column("run_id"), sa.column("at"))
    last = sa.select(sa.func.max(events.c.at)).where(events.c.run_id == runs.c.id).scalar_subquery()
    op.execute(runs.update().where(runs.c.state.in_(ACTIVE)).values(last_event_at=last))


def downgrade() -> None:
    op.drop_column("runs", "last_event_at")
