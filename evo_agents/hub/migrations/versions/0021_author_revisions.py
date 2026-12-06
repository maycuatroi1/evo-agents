"""The revisions an author run writes: each names the run."""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plan_revisions", sa.Column("run_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "plan_revisions_run_id_fkey", "plan_revisions", "runs", ["run_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("plan_revisions_run_id_fkey", "plan_revisions", type_="foreignkey")
    op.drop_column("plan_revisions", "run_id")
