"""Credential shares for one run: credential_shares.run_id."""

import sqlalchemy as sa
from alembic import op

revision = "0247"
down_revision = "0246"
branch_labels = None
depends_on = None

SHARES = "credential_shares"
CHECK = "credential_shares_run_grantee_check"
INDEX = "credential_shares_run_idx"
KEY = "credential_shares_run_id_fkey"

col = sa.column


def upgrade() -> None:
    op.add_column(SHARES, sa.Column("run_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(KEY, SHARES, "runs", ["run_id"], ["id"], ondelete="SET NULL")
    op.create_check_constraint(CHECK, SHARES, sa.or_(col("run_id").is_(None), col("grantee_kind") == "user"))
    op.create_index(INDEX, SHARES, ["run_id"], postgresql_where=col("run_id").is_not(None))


def downgrade() -> None:
    shares = sa.table(
        SHARES,
        col("run_id", sa.BigInteger()),
        col("revoked_at", sa.DateTime(timezone=True)),
        col("revoked_by", sa.BigInteger()),
        col("created_by", sa.BigInteger()),
    )
    still = (shares.c.run_id.is_not(None), shares.c.revoked_at.is_(None))
    op.execute(sa.update(shares).where(*still).values(revoked_at=sa.func.now(), revoked_by=shares.c.created_by))
    op.drop_index(INDEX, table_name=SHARES)
    op.drop_column(SHARES, "run_id")
