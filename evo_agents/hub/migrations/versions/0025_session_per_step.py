"""A plan run with a new agent session for each step, and what a worker's daemon says it does besides its kinds of
run."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("session_per_step", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("workers", sa.Column("features", postgresql.ARRAY(sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("workers", "features")
    op.drop_column("runs", "session_per_step")
