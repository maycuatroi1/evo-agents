"""Who cancelled a run, and why."""

import sqlalchemy as sa
from alembic import op

revision = "0280"
down_revision = "0279"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("cancel_reason", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("cancelled_by", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "cancelled_by")
    op.drop_column("runs", "cancel_reason")
