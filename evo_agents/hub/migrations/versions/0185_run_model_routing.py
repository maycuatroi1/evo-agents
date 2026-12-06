"""The model a run ran on, and what the routing by difficulty did: runs.model_used and runs.routing."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0185"
down_revision = "0184"
branch_labels = None
depends_on = None

TABLE = "runs"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("model_used", sa.Text))
    op.add_column(TABLE, sa.Column("routing", postgresql.JSONB))


def downgrade() -> None:
    op.drop_column(TABLE, "routing")
    op.drop_column(TABLE, "model_used")
