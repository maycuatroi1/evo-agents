"""Tables of agent systems and their revisions."""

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

SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"


def system_tables(metadata: MetaData) -> tuple[Table, Table]:
    name = "agent_systems"
    systems = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("slug", Text, nullable=False),
        Column("name", Text, nullable=False),
        Column("spec", JSONB, nullable=False),
        Column("revision", Integer, nullable=False, server_default="1"),
        Column("entry_profile_id", BigInteger),
        Column("created_by", BigInteger),
        Column("updated_by", BigInteger),
        Column("ops_chat_id", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        Column("is_default", Boolean, nullable=False, server_default=false()),
        Column("ops_paused_at", DateTime(timezone=True)),
        Column("ops_paused_reason", Text),
        Column("ops_failures", Integer, nullable=False, server_default="0"),
        *sandbox_columns(name),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(
            ["entry_profile_id"], ["agent_profiles.id"], ondelete="SET NULL", name=f"{name}_entry_profile_id_fkey"
        ),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_created_by_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        ForeignKeyConstraint(["ops_chat_id"], ["chats.id"], ondelete="SET NULL", name=f"{name}_ops_chat_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "slug", name=f"{name}_project_id_slug_key"),
        CheckConstraint(f"slug ~ '{SLUG_PATTERN}'", name=f"{name}_slug_check"),
        CheckConstraint("jsonb_typeof(spec) = 'object'", name=f"{name}_spec_check"),
    )
    Index(
        f"{name}_entry_profile_key",
        systems.c.entry_profile_id,
        unique=True,
        postgresql_where=systems.c.entry_profile_id.is_not(None),
    )
    Index(f"{name}_default_key", systems.c.project_id, unique=True, postgresql_where=systems.c.is_default)
    rname = "agent_system_revisions"
    revisions = Table(
        rname,
        metadata,
        Column("system_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("spec", JSONB, nullable=False),
        Column("actor_id", BigInteger),
        stamp("created_at"),
        ForeignKeyConstraint(["system_id"], ["agent_systems.id"], ondelete="CASCADE", name=f"{rname}_system_id_fkey"),
        ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL", name=f"{rname}_actor_id_fkey"),
        PrimaryKeyConstraint("system_id", "revision", name=f"{rname}_pkey"),
    )
    return systems, revisions
