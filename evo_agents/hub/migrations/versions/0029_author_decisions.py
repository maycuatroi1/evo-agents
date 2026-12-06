"""The agent of an author run asks its owner decisions too, before its run has a plan."""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

col = sa.column


def upgrade() -> None:
    op.alter_column("decisions", "plan_id", existing_type=sa.Text(), nullable=True)


def downgrade() -> None:
    decisions = sa.table("decisions", col("plan_id"))
    op.execute(decisions.delete().where(decisions.c.plan_id.is_(None)))
    op.alter_column("decisions", "plan_id", existing_type=sa.Text(), nullable=False)
