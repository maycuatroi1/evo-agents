"""The key of a judge run: what it reads and its verdict take more than the worker's token."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("curator_changes", sa.Column("judge_key", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("curator_changes", "judge_key")
