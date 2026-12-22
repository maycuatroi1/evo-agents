"""The reasoning effort a run ran at: runs.effort_used."""

import sqlalchemy as sa
from alembic import op

revision = "0318"
down_revision = "0317"
branch_labels = None
depends_on = None

TABLE = "runs"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("effort_used", sa.Text))


def downgrade() -> None:
    op.drop_column(TABLE, "effort_used")
