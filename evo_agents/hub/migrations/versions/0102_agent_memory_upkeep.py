"""The upkeep of agents' memories: when one was last opened, archived, or found stale."""

import sqlalchemy as sa
from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None

UPKEEP = ("read_at", "archived_at", "stale_at")


def upgrade() -> None:
    for name in UPKEEP:
        op.add_column("memories", sa.Column(name, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for name in reversed(UPKEEP):
        op.drop_column("memories", name)
