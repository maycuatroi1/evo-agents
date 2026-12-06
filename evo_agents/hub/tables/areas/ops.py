"""Tables of a project's queue of operations events: cursors, batches and items. docs/hub.md describes the model."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    false,
)

from evo_agents.hub.tables.columns import fkey, stamp, when


def _cursors(metadata: MetaData) -> Table:
    name = "ops_cursors"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("cursor", BigInteger, nullable=False, server_default="0"),
        stamp("updated_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        PrimaryKeyConstraint("project_id", name="ops_cursors_pkey"),
    )


def _batches(metadata: MetaData) -> Table:
    name = "ops_batches"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("key", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("cause", Text, nullable=False),
        Column("subject", Text, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        stamp("opened_at"),
        Column("closes_at", DateTime(timezone=True), nullable=False),
        when("closed_at"),
        Column("run_id", BigInteger),
        Column("thread_id", BigInteger),
        Column("recurring", Boolean, nullable=False, server_default=false()),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "thread_id", "orchestrator_threads", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="ops_batches_pkey"),
    )
    Index(
        "ops_batches_open_key", table.c.project_id, table.c.key, unique=True, postgresql_where=table.c.state == "open"
    )
    Index("ops_batches_project_idx", table.c.project_id, table.c.id)
    return table


def _items(metadata: MetaData) -> Table:
    name = "ops_items"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("batch_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("event_id", BigInteger),
        Column("kind", Text, nullable=False),
        Column("cause", Text, nullable=False),
        Column("subject", Text, nullable=False),
        Column("run_id", BigInteger),
        Column("decision_id", BigInteger),
        Column("worker_id", BigInteger),
        Column("state", Text, nullable=False, server_default="pending"),
        Column("handled_by", Text),
        stamp("created_at"),
        when("handled_at"),
        fkey(name, "batch_id", "ops_batches", ondelete="CASCADE"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "event_id", "hub_events", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="ops_items_pkey"),
    )
    Index("ops_items_event_key", table.c.event_id, unique=True)
    Index("ops_items_batch_idx", table.c.batch_id)
    Index("ops_items_pending_idx", table.c.project_id, table.c.run_id, postgresql_where=table.c.state == "pending")
    return table


def ops_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    return _cursors(metadata), _batches(metadata), _items(metadata)
