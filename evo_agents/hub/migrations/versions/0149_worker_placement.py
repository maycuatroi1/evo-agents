"""Taints of workers, and the selector and tolerations of runs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0149"
down_revision = "0148"
branch_labels = None
depends_on = None

COLUMNS = (("workers", "taints"), ("runs", "selector"), ("runs", "tolerations"))


def upgrade() -> None:
    for table, name in COLUMNS:
        op.add_column(table, sa.Column(name, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False))


def downgrade() -> None:
    for table, name in reversed(COLUMNS):
        op.drop_column(table, name)
