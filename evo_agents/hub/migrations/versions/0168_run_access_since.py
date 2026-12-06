"""When a run's owner let it run as them (``evo_agents.hub.server.run_access``): runs.as_owner_since."""

import sqlalchemy as sa
from alembic import op

revision = "0168"
down_revision = "0167"
branch_labels = None
depends_on = None

TABLE = "runs"
COLUMN = "as_owner_since"
CHECK = "runs_as_owner_since_check"

col = sa.column


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.DateTime(timezone=True)))
    runs = sa.table(TABLE, col("as_owner"), col("queued_at"), col(COLUMN))
    op.execute(runs.update().values({COLUMN: runs.c.queued_at}).where(runs.c.as_owner.is_(True)))
    op.create_check_constraint(CHECK, TABLE, sa.or_(col("as_owner").is_(True), col(COLUMN).is_(None)))


def downgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
