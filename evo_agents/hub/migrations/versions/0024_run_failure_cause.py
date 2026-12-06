"""Why a run failed, as its worker says it: the cause the Curator's figures count, without guessing from the error."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("failure_cause", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "failure_cause")
