"""Run autonomy: the principal of a run and the snapshot of its effective autonomy."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("principal_id", sa.BigInteger(), nullable=True))
    op.add_column("runs", sa.Column("autonomy", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_foreign_key("runs_principal_id_fkey", "runs", "users", ["principal_id"], ["id"], ondelete="RESTRICT")


def downgrade() -> None:
    op.drop_constraint("runs_principal_id_fkey", "runs", type_="foreignkey")
    op.drop_column("runs", "autonomy")
    op.drop_column("runs", "principal_id")
