"""An index on runs.spawned_by_run_id, for the crew of a run.

Revision ID: 0275
Revises: 0274
Create Date: 2026-11-30

Plan hub-ideas-from-orca, step 8. GET /v1/projects/{p}/runs/{id}/crew lists the runs a run asked by
``spawned_by_run_id``; most runs have none, so the index is partial.
"""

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
