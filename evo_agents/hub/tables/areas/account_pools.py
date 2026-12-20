"""Tables of account pools: named sets of accounts that a project's agents draw from."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    false,
    func,
    not_,
    true,
)

from evo_agents.hub.tables.columns import stamp


def account_pool_tables(metadata: MetaData) -> tuple[Table, Table]:
    pools = Table(
        "account_pools",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("strategy", Text, nullable=False, server_default="round-robin"),
        Column("hard_reserve_pct", SmallInteger, nullable=False, server_default="10"),
        Column("five_hour_ceiling_pct", SmallInteger, nullable=False, server_default="90"),
        Column("owner_id", BigInteger),
        Column("is_default", Boolean, nullable=False, server_default=false()),
        Column("cooldown_seconds", Integer, nullable=False, server_default="3600"),
        Column("failover", Boolean, nullable=False, server_default=true()),
        Column("max_failovers", Integer, nullable=False, server_default="3"),
        Column("updated_at", DateTime(timezone=True)),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="account_pools_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="account_pools_created_by_fkey"),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="account_pools_owner_id_fkey"),
        PrimaryKeyConstraint("id", name="account_pools_pkey"),
    )
    Index(
        "account_pools_name_key",
        pools.c.project_id,
        func.lower(pools.c.name),
        unique=True,
        postgresql_where=not_(pools.c.is_default),
    )
    Index(
        "account_pools_default_key",
        pools.c.project_id,
        pools.c.owner_id,
        unique=True,
        postgresql_where=pools.c.is_default,
    )
    members = Table(
        "account_pool_members",
        metadata,
        Column("pool_id", BigInteger, nullable=False),
        Column("secret_id", BigInteger, nullable=False),
        Column("added_by", BigInteger, nullable=False),
        stamp("added_at"),
        ForeignKeyConstraint(
            ["pool_id"], ["account_pools.id"], ondelete="CASCADE", name="account_pool_members_pool_id_fkey"
        ),
        ForeignKeyConstraint(
            ["secret_id"], ["secrets.id"], ondelete="CASCADE", name="account_pool_members_secret_id_fkey"
        ),
        ForeignKeyConstraint(
            ["added_by"], ["users.id"], ondelete="RESTRICT", name="account_pool_members_added_by_fkey"
        ),
        PrimaryKeyConstraint("pool_id", "secret_id", name="account_pool_members_pkey"),
        Index("account_pool_members_secret_idx", "secret_id"),
    )
    return pools, members
