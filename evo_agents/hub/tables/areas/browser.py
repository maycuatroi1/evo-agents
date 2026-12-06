"""Table of browser identities: Chromium profiles kept logged in, held by one worker."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY

from evo_agents.hub.tables.columns import fkey, stamp, when


def _version(prefix: str) -> list[Column]:
    return [
        Column(f"{prefix}sha256", Text),
        Column(f"{prefix}size", BigInteger),
        Column(f"{prefix}sealed_key", LargeBinary),
        Column(f"{prefix}key_nonce", LargeBinary),
        Column(f"{prefix}key_id", Text),
    ]


def browser_tables(metadata: MetaData) -> Table:
    identities = Table(
        "browser_identities",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("owner_kind", Text, nullable=False),
        Column("owner_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("profile_default", Boolean, nullable=False, server_default="false"),
        Column("name", Text, nullable=False),
        Column("domains", ARRAY(Text), nullable=False),
        Column("worker_id", BigInteger, nullable=False),
        Column("login_url", Text),
        Column("status", Text, nullable=False, server_default="active"),
        Column("version", Integer, nullable=False, server_default="0"),
        Column("held_by_run", BigInteger),
        *_version(""),
        Column("chromium_version", Text),
        when("last_saved_at"),
        Column("last_saved_by", BigInteger),
        *_version("previous_"),
        when("last_used_at"),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        when("deleted_at"),
        fkey("browser_identities", "project_id", "projects", ondelete="RESTRICT"),
        fkey("browser_identities", "owner_id", "users", ondelete="RESTRICT"),
        fkey("browser_identities", "worker_id", "workers", ondelete="RESTRICT"),
        fkey("browser_identities", "held_by_run", "runs", ondelete="SET NULL"),
        fkey("browser_identities", "profile_id", "agent_profiles", ondelete="RESTRICT"),
        fkey("browser_identities", "last_saved_by", "users", ondelete="SET NULL"),
        fkey("browser_identities", "created_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="browser_identities_pkey"),
        Index("browser_identities_worker_idx", "worker_id"),
        Index("browser_identities_held_by_run_idx", "held_by_run"),
    )
    live = identities.c.deleted_at.is_(None)
    Index(
        "browser_identities_member_name_key",
        identities.c.project_id,
        identities.c.owner_id,
        identities.c.name,
        unique=True,
        postgresql_where=(identities.c.owner_kind == "member") & live,
    )
    Index(
        "browser_identities_project_name_key",
        identities.c.project_id,
        identities.c.name,
        unique=True,
        postgresql_where=(identities.c.owner_kind == "project") & live,
    )
    Index(
        "browser_identities_profile_name_key",
        identities.c.profile_id,
        identities.c.name,
        unique=True,
        postgresql_where=(identities.c.owner_kind == "agent") & live,
    )
    Index(
        "browser_identities_profile_default_key",
        identities.c.profile_id,
        unique=True,
        postgresql_where=identities.c.profile_default & live,
    )
    return identities
