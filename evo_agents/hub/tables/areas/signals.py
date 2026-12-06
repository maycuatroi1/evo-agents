"""Tables of signals, their keys and ingest keys, and the hub events the Loop reads."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Double,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp

KEY_NAME = r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,5}$"
KINDS = ("number", "feedback")
VIAS = ("ingest", "member", "run")
INGEST_NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
MAX_KEY_NAME_CHARS = 200
MAX_UNIT_CHARS = 50
MAX_DESCRIPTION_CHARS = 2_000
MAX_SOURCE_CHARS = 200
MAX_LEVEL_CHARS = 100
MAX_TEXT_BYTES = 4_096
MAX_TENANT_CHARS = 100
MAX_EXTERNAL_ID_CHARS = 200


def _keys(metadata: MetaData) -> Table:
    name = "signal_keys"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("unit", Text, nullable=False, server_default=""),
        Column("description", Text, nullable=False, server_default=""),
        Column("source", Text, nullable=False, server_default=""),
        Column("level", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("archived_at", DateTime(timezone=True)),
        Column("archived_by", BigInteger),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        fkey(name, "archived_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="signal_keys_pkey"),
        UniqueConstraint("project_id", "name", name="signal_keys_name_key"),
    )


def _ingest_keys(metadata: MetaData) -> Table:
    name = "signal_ingest_keys"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("token_hash", Text, nullable=False),
        Column("max_level", Text, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("last_used_at", DateTime(timezone=True)),
        Column("window_started_at", DateTime(timezone=True)),
        Column("window_batches", Integer, nullable=False, server_default="0"),
        Column("revoked_at", DateTime(timezone=True)),
        Column("revoked_by", BigInteger),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        fkey(name, "revoked_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="signal_ingest_keys_pkey"),
        UniqueConstraint("token_hash", name="signal_ingest_keys_token_hash_key"),
    )
    live = table.c.revoked_at.is_(None)
    Index("signal_ingest_keys_name_key", table.c.project_id, table.c.name, unique=True, postgresql_where=live)
    return table


def _signals(metadata: MetaData) -> Table:
    name = "signals"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("key_id", BigInteger, nullable=False),
        Column("value", Double),
        Column("text", Text),
        Column("source", Text, nullable=False, server_default=""),
        Column("measured_at", DateTime(timezone=True), nullable=False),
        Column("tenant", Text),
        Column("synthetic", Boolean, nullable=False, server_default=false()),
        Column("external_id", Text),
        Column("label", JSONB, nullable=False),
        Column("via", Text, nullable=False),
        Column("ingest_key_id", BigInteger),
        Column("user_id", BigInteger),
        Column("run_id", BigInteger),
        Column("batch_id", Uuid, nullable=False),
        stamp("received_at"),
        fkey(name, "project_id", "projects", ondelete="RESTRICT"),
        fkey(name, "key_id", "signal_keys", ondelete="RESTRICT"),
        fkey(name, "ingest_key_id", "signal_ingest_keys", ondelete="RESTRICT"),
        fkey(name, "user_id", "users", ondelete="RESTRICT"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="signals_pkey"),
        Index("signals_key_idx", "key_id", "measured_at"),
        Index("signals_received_idx", "project_id", "received_at"),
    )
    c = table.c
    by_key = (c.ingest_key_id.is_not(None)) & (c.external_id.is_not(None))
    Index("signals_ingest_external_key", c.ingest_key_id, c.external_id, unique=True, postgresql_where=by_key)
    by_member = (c.ingest_key_id.is_(None)) & (c.external_id.is_not(None))
    Index(
        "signals_member_external_key", c.project_id, c.user_id, c.external_id, unique=True, postgresql_where=by_member
    )
    return table


def _events(metadata: MetaData) -> Table:
    name = "hub_events"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("payload", JSONB, nullable=False),
        stamp("created_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="hub_events_pkey"),
        Index("hub_events_project_idx", "project_id", "id"),
    )


def signal_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table]:
    keys, ingest_keys = _keys(metadata), _ingest_keys(metadata)
    return keys, _signals(metadata), ingest_keys, _events(metadata)
