"""An index on runs.spawned_by_run_id, for the crew of a run."""

import sqlalchemy as sa
from alembic import op

revision = "0275"
down_revision = "0274"
branch_labels = None
depends_on = None

INDEX = "runs_spawned_by_idx"


def upgrade() -> None:
    op.create_index(INDEX, "runs", ["spawned_by_run_id"], postgresql_where=sa.column("spawned_by_run_id").is_not(None))


def downgrade() -> None:
    op.drop_index(INDEX, table_name="runs")
