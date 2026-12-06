"""Plan traces: the plan a system was given to run, on the trace its dispatch opened."""

import sqlalchemy as sa
from alembic import op

revision = "0237"
down_revision = "0236"
branch_labels = None
depends_on = None

INDEX = "system_traces_plan_idx"


def upgrade() -> None:
    op.add_column("system_traces", sa.Column("plan_id", sa.Text(), nullable=True))
    op.add_column("system_traces", sa.Column("plan_revision", sa.Integer(), nullable=True))
    op.create_index(
        INDEX, "system_traces", ["project_id", "plan_id"], postgresql_where=sa.column("plan_id").is_not(None)
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name="system_traces")
    op.drop_column("system_traces", "plan_revision")
    op.drop_column("system_traces", "plan_id")
