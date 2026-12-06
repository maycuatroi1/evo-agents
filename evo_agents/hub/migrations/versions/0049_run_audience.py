"""What the agent of each run was shown, as an audience, so the memories it writes carry it."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    column = sa.Column("seen_audience", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False)
    op.add_column("runs", column)


def downgrade() -> None:
    op.drop_column("runs", "seen_audience")
