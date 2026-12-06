"""Worker health: the free disk of a worker's worktrees and the login of each of its runtimes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0239"
down_revision = "0238"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workers", sa.Column("health", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("workers", "health")
