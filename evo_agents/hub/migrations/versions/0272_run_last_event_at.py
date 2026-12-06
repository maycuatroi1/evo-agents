"""When a run last wrote an event: runs.last_event_at."""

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
