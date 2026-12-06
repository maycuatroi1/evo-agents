"""Leases under a credential share: credential_leases.principal_id and share_id, run_accounts.how "shared"."""

import sqlalchemy as sa
from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None

LEASES, RUN_ACCOUNTS = "credential_leases", "run_accounts"
OLD_CHOICES = ("manual", "worker", "charter", "pool", "cooling")
CHOICES = (*OLD_CHOICES, "shared")
HOW_CHECK = "run_accounts_how_check"

col = sa.column


def upgrade() -> None:
    op.add_column(LEASES, sa.Column("principal_id", sa.BigInteger(), nullable=True))
    op.add_column(LEASES, sa.Column("share_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(f"{LEASES}_principal_id_fkey", LEASES, "users", ["principal_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key(
        f"{LEASES}_share_id_fkey", LEASES, "credential_shares", ["share_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(
        f"{LEASES}_share_idx",
        LEASES,
        ["share_id"],
        postgresql_where=col("share_id").is_not(None),
    )
    leases = sa.table(LEASES, col("run_id"), col("principal_id"))
    runs = sa.table("runs", col("id"), col("dispatched_by"))
    op.execute(
        leases.update()
        .values(principal_id=runs.c.dispatched_by)
        .where(runs.c.id == leases.c.run_id, leases.c.principal_id.is_(None))
    )
    op.drop_constraint(HOW_CHECK, RUN_ACCOUNTS, type_="check")
    op.create_check_constraint(HOW_CHECK, RUN_ACCOUNTS, col("how").in_(CHOICES))


def downgrade() -> None:
    taken = sa.table(RUN_ACCOUNTS, col("how"))
    op.execute(taken.update().values(how="pool").where(taken.c.how == "shared"))
    op.drop_constraint(HOW_CHECK, RUN_ACCOUNTS, type_="check")
    op.create_check_constraint(HOW_CHECK, RUN_ACCOUNTS, col("how").in_(OLD_CHOICES))
    op.drop_index(f"{LEASES}_share_idx", table_name=LEASES)
    op.drop_constraint(f"{LEASES}_share_id_fkey", LEASES, type_="foreignkey")
    op.drop_constraint(f"{LEASES}_principal_id_fkey", LEASES, type_="foreignkey")
    op.drop_column(LEASES, "share_id")
    op.drop_column(LEASES, "principal_id")
