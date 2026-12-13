"""Tables of the org chart, autonomy ceilings, preferences and stops, and worker shares."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import fkey, sandbox_columns, stamp


def units_table(metadata: MetaData) -> Table:
    units = Table(
        "org_units",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("parent_id", BigInteger),
        Column("slug", Text, nullable=False),
        Column("name", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("ends_on", Date),
        Column("archived_at", DateTime(timezone=True)),
        Column("revision", Integer, nullable=False, server_default="1"),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        fkey("org_units", "parent_id", "org_units", "RESTRICT"),
        fkey("org_units", "created_by", "users", "RESTRICT"),
        PrimaryKeyConstraint("id", name="org_units_pkey"),
        UniqueConstraint("slug", name="org_units_slug_key"),
        Index("org_units_parent_idx", "parent_id"),
    )
    Index("org_units_one_root_key", units.c.kind, unique=True, postgresql_where=units.c.parent_id.is_(None))
    return units


def seats_table(metadata: MetaData) -> Table:
    seats = Table(
        "org_seats",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("unit_id", BigInteger, nullable=False),
        Column("user_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("role", Text, nullable=False),
        Column("is_primary", Boolean, nullable=False, server_default=false()),
        Column("reports_to", BigInteger),
        Column("sponsor_id", BigInteger),
        Column("starts_on", Date, nullable=False, server_default=func.current_date()),
        Column("ends_on", Date),
        Column("ended_at", DateTime(timezone=True)),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        *sandbox_columns("org_seats"),
        fkey("org_seats", "unit_id", "org_units", "RESTRICT"),
        fkey("org_seats", "user_id", "users", "CASCADE"),
        fkey("org_seats", "profile_id", "agent_profiles", "CASCADE"),
        fkey("org_seats", "reports_to", "org_seats", "RESTRICT"),
        fkey("org_seats", "sponsor_id", "users", "RESTRICT"),
        fkey("org_seats", "created_by", "users", "RESTRICT"),
        PrimaryKeyConstraint("id", name="org_seats_pkey"),
        Index("org_seats_unit_idx", "unit_id"),
        Index("org_seats_user_idx", "user_id"),
    )
    live = seats.c.ended_at.is_(None)
    Index(
        "org_seats_one_primary_key",
        seats.c.user_id,
        unique=True,
        postgresql_where=seats.c.is_primary & live & seats.c.user_id.is_not(None),
    )
    Index(
        "org_seats_one_agent_key",
        seats.c.profile_id,
        unique=True,
        postgresql_where=live & seats.c.profile_id.is_not(None),
    )
    return seats


def ceilings_table(metadata: MetaData) -> Table:
    return Table(
        "autonomy_ceilings",
        metadata,
        Column("scope", Text, nullable=False),
        Column("scope_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("level", Text, nullable=False),
        Column("note", Text),
        Column("author_id", BigInteger),
        stamp("created_at"),
        Column("overrides", JSONB, nullable=False, server_default="{}"),
        Column("environments", ARRAY(Text), nullable=False, server_default="{}"),
        Column("workers", ARRAY(Text), nullable=False, server_default="{}"),
        fkey("autonomy_ceilings", "author_id", "users", "RESTRICT"),
        PrimaryKeyConstraint("scope", "scope_id", "revision", name="autonomy_ceilings_pkey"),
    )


def prefs_table(metadata: MetaData) -> Table:
    return Table(
        "autonomy_prefs",
        metadata,
        Column("user_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("level", Text, nullable=False),
        Column("overrides", JSONB, nullable=False, server_default="{}"),
        stamp("created_at"),
        fkey("autonomy_prefs", "user_id", "users", "CASCADE"),
        PrimaryKeyConstraint("user_id", "revision", name="autonomy_prefs_pkey"),
    )


def stops_table(metadata: MetaData) -> Table:
    stops = Table(
        "autonomy_stops",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("scope", Text, nullable=False),
        Column("user_id", BigInteger),
        Column("unit_id", BigInteger),
        Column("reason", Text),
        Column("stopped_by", BigInteger, nullable=False),
        stamp("stopped_at"),
        Column("lifted_by", BigInteger),
        Column("lifted_at", DateTime(timezone=True)),
        fkey("autonomy_stops", "user_id", "users", "CASCADE"),
        fkey("autonomy_stops", "unit_id", "org_units", "RESTRICT"),
        fkey("autonomy_stops", "stopped_by", "users", "RESTRICT"),
        fkey("autonomy_stops", "lifted_by", "users", "RESTRICT"),
        PrimaryKeyConstraint("id", name="autonomy_stops_pkey"),
    )
    Index("autonomy_stops_live_idx", stops.c.scope, postgresql_where=stops.c.lifted_at.is_(None))
    return stops


def run_columns(runs: Table) -> None:
    runs.append_column(Column("principal_id", BigInteger))
    runs.append_column(Column("autonomy", JSONB))
    runs.append_constraint(fkey("runs", "principal_id", "users", "RESTRICT"))


def secret_columns(secrets: Table) -> None:
    secrets.append_column(Column("environment", Text))


def worker_shares_table(metadata: MetaData) -> Table:
    return Table(
        "worker_shares",
        metadata,
        Column("worker_id", BigInteger, nullable=False),
        Column("unit_id", BigInteger, nullable=False),
        Column("created_by", BigInteger),
        stamp("created_at"),
        fkey("worker_shares", "worker_id", "workers", "CASCADE"),
        fkey("worker_shares", "unit_id", "org_units", "RESTRICT"),
        fkey("worker_shares", "created_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("worker_id", "unit_id", name="worker_shares_pkey"),
        Index("worker_shares_unit_idx", "unit_id"),
    )


def org_tables(metadata: MetaData, runs: Table, secrets: Table) -> tuple[Table, ...]:
    run_columns(runs)
    secret_columns(secrets)
    units, seats = units_table(metadata), seats_table(metadata)
    ceilings, prefs, stops = ceilings_table(metadata), prefs_table(metadata), stops_table(metadata)
    return units, seats, ceilings, prefs, stops, worker_shares_table(metadata)
