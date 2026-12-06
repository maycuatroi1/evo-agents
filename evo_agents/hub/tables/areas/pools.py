"""Tables of worker pools, their projects and join tokens."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY

from evo_agents.hub.tables.columns import id_column, stamp


def _texts(name: str) -> Column:
    return Column(name, ARRAY(Text), nullable=False, server_default="{}")


def pools_table(metadata: MetaData) -> Table:
    pools = Table(
        "worker_pools",
        metadata,
        id_column(),
        Column("owner_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("agent_id", BigInteger),
        Column("slots", SmallInteger, nullable=False, server_default="1"),
        _texts("labels"),
        _texts("taints"),
        _texts("accepted_findings"),
        Column("reap_after_days", SmallInteger, nullable=False, server_default="7"),
        stamp("created_at"),
        stamp("updated_at"),
        Column("empty_notified_at", DateTime(timezone=True)),
        Column("kg_shared", Boolean, nullable=False, server_default=false()),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="worker_pools_owner_id_fkey"),
        ForeignKeyConstraint(
            ["agent_id"], ["agent_profiles.id"], ondelete="RESTRICT", name="worker_pools_agent_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="worker_pools_pkey"),
    )
    Index("worker_pools_name_key", pools.c.owner_id, func.lower(pools.c.name), unique=True)
    Index("worker_pools_agent_key", pools.c.agent_id, unique=True, postgresql_where=pools.c.agent_id.is_not(None))
    Index("worker_pools_kg_shared_key", pools.c.kg_shared, unique=True, postgresql_where=pools.c.kg_shared)
    return pools


def pool_projects_table(metadata: MetaData) -> Table:
    return Table(
        "worker_pool_projects",
        metadata,
        Column("pool_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        ForeignKeyConstraint(
            ["pool_id"], ["worker_pools.id"], ondelete="CASCADE", name="worker_pool_projects_pool_id_fkey"
        ),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="worker_pool_projects_project_id_fkey"
        ),
        PrimaryKeyConstraint("pool_id", "project_id", name="worker_pool_projects_pkey"),
    )


def join_tokens_table(metadata: MetaData) -> Table:
    tokens = Table(
        "worker_join_tokens",
        metadata,
        id_column(),
        Column("pool_id", BigInteger, nullable=False),
        Column("token_hash", Text, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        Column("max_uses", SmallInteger, nullable=False),
        Column("uses", SmallInteger, nullable=False, server_default="0"),
        Column("last_used_at", DateTime(timezone=True)),
        Column("revoked_at", DateTime(timezone=True)),
        ForeignKeyConstraint(
            ["pool_id"], ["worker_pools.id"], ondelete="CASCADE", name="worker_join_tokens_pool_id_fkey"
        ),
        ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="RESTRICT", name="worker_join_tokens_created_by_fkey"
        ),
        PrimaryKeyConstraint("id", name="worker_join_tokens_pkey"),
        UniqueConstraint("token_hash", name="worker_join_tokens_token_hash_key"),
    )
    Index("worker_join_tokens_pool_idx", tokens.c.pool_id)
    return tokens


def pool_tables(metadata: MetaData, workers: Table) -> tuple[Table, Table, Table]:
    pools = pools_table(metadata)
    workers.append_column(Column("pool_id", BigInteger))
    workers.append_constraint(
        ForeignKeyConstraint(["pool_id"], ["worker_pools.id"], ondelete="RESTRICT", name="workers_pool_id_fkey")
    )
    Index("workers_pool_idx", workers.c.pool_id, postgresql_where=workers.c.pool_id.is_not(None))
    return pools, pool_projects_table(metadata), join_tokens_table(metadata)


def placement_columns(workers: Table, runs: Table) -> None:
    workers.append_column(_texts("taints"))
    runs.append_column(_texts("selector"))
    runs.append_column(_texts("tolerations"))
