"""A local run's spend from the transcripts of its session: runs.spend_transcripts."""

import sqlalchemy as sa
from alembic import op

revision = "0211"
down_revision = "0210"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("spend_transcripts", sa.Text()))


def downgrade() -> None:
    op.drop_column("runs", "spend_transcripts")
