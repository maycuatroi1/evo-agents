"""Shared workers narrowed to units of the org chart: worker_shares."""

import sqlalchemy as sa
from alembic import op

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None

SHARES = "worker_shares"

col = sa.column


def _key(column: str, target: str, ondelete: str):
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{SHARES}_{column}_fkey")


def upgrade() -> None:
    op.create_table(
        SHARES,
        sa.Column("worker_id", sa.BigInteger(), nullable=False),
        sa.Column("unit_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("worker_id", "workers", "CASCADE"),
        _key("unit_id", "org_units", "RESTRICT"),
        _key("created_by", "users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("worker_id", "unit_id", name=f"{SHARES}_pkey"),
    )
    op.create_index(f"{SHARES}_unit_idx", SHARES, ["unit_id"])


def downgrade() -> None:
    workers, shares = sa.table("workers", col("id"), col("shared")), sa.table(SHARES, col("worker_id"))
    narrowed = sa.exists().where(shares.c.worker_id == workers.c.id)
    op.execute(workers.update().values(shared=False).where(narrowed))
    op.drop_table(SHARES)
