"""Default pools leave the unique key of pool names and take their owner's current login as their name.

Revision ID: 0313 (revises 0312)."""

import sqlalchemy as sa
from alembic import op

revision = "0313"
down_revision = "0312"
branch_labels = None
depends_on = None

POOLS = "account_pools"
NAME_KEY = f"{POOLS}_name_key"
DEFAULT_PREFIX = "default:"

col = sa.column


def _rename_defaults() -> None:
    pools = sa.table(POOLS, col("owner_id"), col("is_default"), col("name"))
    users = sa.table("users", col("id"), col("login"))
    login = sa.select(users.c.login).where(users.c.id == pools.c.owner_id).scalar_subquery()
    fresh = sa.literal(DEFAULT_PREFIX) + login
    op.execute(pools.update().where(pools.c.is_default, pools.c.name != fresh).values(name=fresh))


def upgrade() -> None:
    op.drop_index(NAME_KEY, table_name=POOLS)
    _rename_defaults()
    op.create_index(
        NAME_KEY,
        POOLS,
        ["project_id", sa.func.lower(col("name"))],
        unique=True,
        postgresql_where=sa.not_(col("is_default")),
    )


def downgrade() -> None:
    op.drop_index(NAME_KEY, table_name=POOLS)
    _rename_defaults()
    op.create_index(NAME_KEY, POOLS, ["project_id", sa.func.lower(col("name"))], unique=True)
