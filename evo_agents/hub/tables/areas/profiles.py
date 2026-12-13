"""Tables of agent profiles and their versions."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import sandbox_columns, stamp


def _profile_of(table: Table) -> None:
    table.append_column(Column("profile_id", BigInteger))
    table.append_column(Column("profile_version", Integer))
    table.append_constraint(
        ForeignKeyConstraint(
            ["profile_id", "profile_version"],
            ["agent_profile_versions.profile_id", "agent_profile_versions.version"],
            ondelete="RESTRICT",
            name=f"{table.name}_profile_fkey",
        )
    )


def profile_tables(metadata: MetaData, runs: Table, credential_leases: Table) -> tuple[Table, Table]:
    agent_profiles = Table(
        "agent_profiles",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("handle", Text, nullable=False),
        Column("name", Text, nullable=False),
        Column("description", Text, nullable=False, server_default=""),
        Column("instructions", Text, nullable=False, server_default=""),
        Column("color", Text, nullable=False),
        Column("avatar_sha256", Text),
        Column("is_default", Boolean, nullable=False, server_default=false()),
        Column("permissions", JSONB, nullable=False),
        Column("packs", JSONB, nullable=False, server_default="[]"),
        Column("starters", JSONB, nullable=False, server_default="[]"),
        Column("runs_on", Text, nullable=False, server_default="worker"),
        Column("account_pool_id", BigInteger),
        Column("version", Integer, nullable=False, server_default="1"),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        stamp("updated_at"),
        Column("deleted_at", DateTime(timezone=True)),
        *sandbox_columns("agent_profiles"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="agent_profiles_created_by_fkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="RESTRICT", name="agent_profiles_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["account_pool_id"], ["account_pools.id"], ondelete="RESTRICT", name="agent_profiles_account_pool_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="agent_profiles_pkey"),
        UniqueConstraint("handle", name="agent_profiles_handle_key"),
        Index("agent_profiles_project_idx", "project_id", "handle"),
        CheckConstraint("runs_on in ('worker', 'hub')", name="agent_profiles_runs_on_check"),
    )
    Index(
        "agent_profiles_default_key",
        agent_profiles.c.project_id,
        unique=True,
        postgresql_where=agent_profiles.c.is_default,
    )
    agent_profile_versions = Table(
        "agent_profile_versions",
        metadata,
        Column("profile_id", BigInteger, nullable=False),
        Column("version", Integer, nullable=False),
        Column("body", JSONB, nullable=False),
        Column("changed_by", BigInteger, nullable=False),
        stamp("changed_at"),
        ForeignKeyConstraint(
            ["changed_by"], ["users.id"], ondelete="RESTRICT", name="agent_profile_versions_changed_by_fkey"
        ),
        ForeignKeyConstraint(
            ["profile_id"], ["agent_profiles.id"], ondelete="RESTRICT", name="agent_profile_versions_profile_id_fkey"
        ),
        PrimaryKeyConstraint("profile_id", "version", name="agent_profile_versions_pkey"),
    )
    _profile_of(runs)
    _profile_of(credential_leases)
    Index(
        "runs_profile_idx",
        runs.c.profile_id,
        runs.c.id.desc(),
        postgresql_where=runs.c.profile_id.is_not(None),
    )
    return agent_profiles, agent_profile_versions
