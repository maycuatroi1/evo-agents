"""Guards of a graph element: kg_nodes.label_guards and kg_edges.label_guards."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0267"
down_revision = "0266"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("kg_nodes", "kg_edges"):
        op.add_column(table, sa.Column("label_guards", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    for table in ("kg_nodes", "kg_edges"):
        op.drop_column(table, "label_guards")
