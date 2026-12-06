"""Tables of a project's Loop: its state, work items and their events (contract loop/1)."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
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

from evo_agents.hub.tables.columns import fkey, stamp, when

FINISHED = ("done", "cancelled")


def _states(metadata: MetaData) -> Table:
    name = "loop_states"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("enabled", Boolean, nullable=False, server_default=false()),
        when("enabled_at"),
        Column("cursor", BigInteger, nullable=False, server_default="0"),
        Column("breaker", Text, nullable=False, server_default="armed"),
        Column("breaker_reason", Text),
        when("tripped_at"),
        Column("resumed_by", BigInteger),
        when("resumed_at"),
        when("ticked_at"),
        stamp("updated_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "resumed_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("project_id", name="loop_states_pkey"),
    )


def _items(metadata: MetaData) -> Table:
    name = "loop_items"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("cycle", Text, nullable=False),
        Column("key", Text, nullable=False),
        Column("goal_id", BigInteger),
        Column("claim_id", BigInteger),
        Column("srs_document_id", BigInteger),
        Column("use_case", Text),
        Column("srs_version", Integer),
        Column("task_id", BigInteger),
        Column("plan_id", Text),
        Column("run_id", BigInteger),
        Column("parent_id", BigInteger),
        Column("state", Text, nullable=False, server_default="queued"),
        Column("reason", Text),
        Column("detail", JSONB, nullable=False, server_default="{}"),
        Column("attempts", Integer, nullable=False, server_default="0"),
        Column("failures", Integer, nullable=False, server_default="0"),
        Column("owner", Text),
        Column("engine", Text, nullable=False),
        Column("event_id", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        when("finished_at"),
        Column("problem_id", BigInteger),
        Column("opportunity_id", BigInteger),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "goal_id", "goals", ondelete="SET NULL"),
        fkey(name, "claim_id", "canvas_claims", ondelete="SET NULL"),
        fkey(name, "srs_document_id", "srs_documents", ondelete="SET NULL"),
        fkey(name, "task_id", "tasks_items", ondelete="SET NULL"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "parent_id", "loop_items", ondelete="SET NULL"),
        fkey(name, "event_id", "hub_events", ondelete="SET NULL"),
        fkey(name, "problem_id", "problems", ondelete="SET NULL"),
        fkey(name, "opportunity_id", "opportunities", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="loop_items_pkey"),
        UniqueConstraint("project_id", "key", name="loop_items_key_key"),
    )
    Index(
        "loop_items_open_idx",
        table.c.project_id,
        table.c.state,
        postgresql_where=table.c.state.not_in(FINISHED),
    )
    Index("loop_items_claim_idx", table.c.claim_id, postgresql_where=table.c.claim_id.is_not(None))
    Index("loop_items_run_idx", table.c.run_id, postgresql_where=table.c.run_id.is_not(None))
    Index("loop_items_problem_idx", table.c.problem_id, postgresql_where=table.c.problem_id.is_not(None))
    Index("loop_items_opportunity_idx", table.c.opportunity_id, postgresql_where=table.c.opportunity_id.is_not(None))
    return table


def _events(metadata: MetaData) -> Table:
    name = "loop_item_events"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("item_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("state", Text, nullable=False),
        Column("reason", Text),
        Column("run_id", BigInteger),
        Column("event_id", BigInteger),
        Column("detail", JSONB, nullable=False, server_default="{}"),
        stamp("at"),
        fkey(name, "item_id", "loop_items", ondelete="CASCADE"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "event_id", "hub_events", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="loop_item_events_pkey"),
        Index("loop_item_events_item_idx", "item_id", "id"),
    )
    Index("loop_item_events_run_idx", table.c.run_id, postgresql_where=table.c.run_id.is_not(None))
    return table


def loop_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    return _states(metadata), _items(metadata), _events(metadata)
