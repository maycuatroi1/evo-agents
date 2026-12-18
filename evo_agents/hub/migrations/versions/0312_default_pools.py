"""Default pools: the whole policy on every account pool, and each member's policy of a project as a Default pool.

Revision ID: 0312 (revises 0311)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import insert as pg_insert

revision = "0312"
down_revision = "0311"
branch_labels = None
depends_on = None

POOLS = "account_pools"
NAME_CHECK = f"{POOLS}_name_check"
DEFAULT_KEY = f"{POOLS}_default_key"
MAX_NAME_CHARS = 40
MIN_COOLDOWN_SECONDS = 60
MAX_COOLDOWN_SECONDS = 7 * 24 * 3600
MAX_FAILOVERS = 20
DEFAULT_PREFIX = "default:"
COPIED = ("strategy", "cooldown_seconds", "failover", "max_failovers", "hard_reserve_pct", "five_hour_ceiling_pct")

col = sa.column


def upgrade() -> None:
    op.add_column(POOLS, sa.Column("owner_id", sa.BigInteger(), nullable=True))
    op.add_column(POOLS, sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(POOLS, sa.Column("cooldown_seconds", sa.Integer(), server_default="3600", nullable=False))
    op.add_column(POOLS, sa.Column("failover", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column(POOLS, sa.Column("max_failovers", sa.Integer(), server_default="3", nullable=False))
    op.add_column(POOLS, sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(f"{POOLS}_owner_id_fkey", POOLS, "users", ["owner_id"], ["id"], ondelete="CASCADE")
    op.create_check_constraint(
        f"{POOLS}_cooldown_check", POOLS, col("cooldown_seconds").between(MIN_COOLDOWN_SECONDS, MAX_COOLDOWN_SECONDS)
    )
    op.create_check_constraint(f"{POOLS}_failovers_check", POOLS, col("max_failovers").between(0, MAX_FAILOVERS))
    op.create_check_constraint(
        f"{POOLS}_default_owner_check", POOLS, sa.or_(sa.not_(col("is_default")), col("owner_id").is_not(None))
    )
    # A GitHub login runs to 39 characters, so "default:<login>" can pass the 40 an admin's pool name may hold.
    op.drop_constraint(NAME_CHECK, POOLS, type_="check")
    op.create_check_constraint(
        NAME_CHECK,
        POOLS,
        sa.or_(col("is_default"), sa.func.char_length(col("name")).between(1, MAX_NAME_CHARS)),
    )
    op.create_index(DEFAULT_KEY, POOLS, ["project_id", "owner_id"], unique=True, postgresql_where=col("is_default"))
    _backfill()


def _backfill() -> None:
    policies = sa.table(
        "account_policies", col("owner_id"), col("project_id"), col("updated_at"), *(col(c) for c in COPIED)
    )
    users = sa.table("users", col("id"), col("login"))
    pools = sa.table(
        POOLS,
        col("project_id"),
        col("owner_id"),
        col("is_default"),
        col("name"),
        col("created_by"),
        col("updated_at"),
        *map(col, COPIED),
    )
    rows = sa.select(
        policies.c.project_id,
        policies.c.owner_id,
        sa.true(),
        sa.literal(DEFAULT_PREFIX) + users.c.login,
        policies.c.owner_id,
        policies.c.updated_at,
        *(policies.c[c] for c in COPIED),
    ).join_from(policies, users, users.c.id == policies.c.owner_id)
    names = ["project_id", "owner_id", "is_default", "name", "created_by", "updated_at", *COPIED]
    op.execute(pg_insert(pools).from_select(names, rows).on_conflict_do_nothing())


def downgrade() -> None:
    op.execute(sa.table(POOLS, col("is_default")).delete().where(col("is_default")))
    op.drop_index(DEFAULT_KEY, table_name=POOLS)
    op.drop_constraint(NAME_CHECK, POOLS, type_="check")
    op.create_check_constraint(NAME_CHECK, POOLS, sa.func.char_length(col("name")).between(1, MAX_NAME_CHARS))
    op.drop_constraint(f"{POOLS}_default_owner_check", POOLS, type_="check")
    op.drop_constraint(f"{POOLS}_failovers_check", POOLS, type_="check")
    op.drop_constraint(f"{POOLS}_cooldown_check", POOLS, type_="check")
    op.drop_constraint(f"{POOLS}_owner_id_fkey", POOLS, type_="foreignkey")
    for name in ("updated_at", "max_failovers", "failover", "cooldown_seconds", "is_default", "owner_id"):
        op.drop_column(POOLS, name)
