"""What a task came to, as a field of its own: tasks_items.outcome_md."""

import sqlalchemy as sa
from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks_items", sa.Column("outcome_md", sa.Text(), server_default="", nullable=False))


def downgrade() -> None:
    op.drop_column("tasks_items", "outcome_md")
