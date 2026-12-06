"""What each pushed run's log says of its source, kept with the run: kg_ingests and kg_pending_runs gain status,
lineage, epoch, run_started_at, run_finished_at and cursor."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0252"
down_revision = "0251"
branch_labels = None
depends_on = None

TABLES = ("kg_ingests", "kg_pending_runs")
TEXT_COLUMNS = ("status", "lineage", "epoch", "run_started_at", "run_finished_at")


def upgrade() -> None:
    for table in TABLES:
        for name in TEXT_COLUMNS:
            op.add_column(table, sa.Column(name, sa.Text(), nullable=True))
        op.add_column(table, sa.Column("cursor", JSONB(), nullable=True))
    op.create_index("kg_ingests_source_idx", "kg_ingests", ["project_id", "source"])


def downgrade() -> None:
    op.drop_index("kg_ingests_source_idx", table_name="kg_ingests")
    for table in TABLES:
        for name in (*TEXT_COLUMNS, "cursor"):
            op.drop_column(table, name)
