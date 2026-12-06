"""A chat run that another agent's run asked for: runs.spawned_by_run_id and runs.spawned_wait_id."""

import sqlalchemy as sa
from alembic import op

revision = "0214"
down_revision = "0213"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("spawned_by_run_id", sa.BigInteger()))
    op.add_column("runs", sa.Column("spawned_wait_id", sa.BigInteger()))
    op.create_foreign_key(
        "runs_spawned_by_run_id_fkey", "runs", "runs", ["spawned_by_run_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "runs_spawned_wait_id_fkey", "runs", "decisions", ["spawned_wait_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("runs_spawned_wait_id_fkey", "runs", type_="foreignkey")
    op.drop_constraint("runs_spawned_by_run_id_fkey", "runs", type_="foreignkey")
    op.drop_column("runs", "spawned_wait_id")
    op.drop_column("runs", "spawned_by_run_id")
