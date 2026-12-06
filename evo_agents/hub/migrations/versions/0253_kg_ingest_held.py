"""The removals a pushed run's deletion guard held back and the scopes it listed completely, kept with the run:
kg_ingests and kg_pending_runs gain held and listed."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0253"
down_revision = "0252"
branch_labels = None
depends_on = None

TABLES = ("kg_ingests", "kg_pending_runs")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("held", JSONB(), nullable=True))
        op.add_column(table, sa.Column("listed", JSONB(), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "listed")
        op.drop_column(table, "held")
