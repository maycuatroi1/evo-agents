"""Ledger of the delivery state of each use case of an SRS document."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    column,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp

STATES = ("delivered", "undelivered", "unknown", "delivering")
SOURCES = ("kg", "admin", "deliver")


def delivery_table(metadata: MetaData) -> Table:
    name = "srs_delivery"
    table = Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("code_key", Text, nullable=False),
        Column("code", Text, nullable=False),
        Column("state", Text, nullable=False),
        Column("source", Text, nullable=False),
        Column("evidence", JSONB, nullable=False, server_default="{}"),
        Column("goal_id", BigInteger),
        Column("item_id", BigInteger),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "goal_id", "goals", ondelete="SET NULL"),
        fkey(name, "item_id", "loop_items", ondelete="SET NULL"),
        fkey(name, "updated_by", "users", ondelete="SET NULL"),
        CheckConstraint(column("state").in_(STATES), name=f"{name}_state_check"),
        CheckConstraint(column("source").in_(SOURCES), name=f"{name}_source_check"),
        PrimaryKeyConstraint("document_id", "code_key", name="srs_delivery_pkey"),
    )
    Index("srs_delivery_project_idx", table.c.project_id, table.c.state)
    return table


def baseline_table(metadata: MetaData) -> Table:
    name = "srs_baselines"
    return Table(
        name,
        metadata,
        Column("goal_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("document_id", BigInteger, nullable=False),
        Column("confirmed_by", BigInteger),
        Column("counts", JSONB, nullable=False, server_default="{}"),
        stamp("confirmed_at"),
        fkey(name, "goal_id", "goals", ondelete="CASCADE"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "document_id", "srs_documents", ondelete="CASCADE"),
        fkey(name, "confirmed_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("goal_id", name="srs_baselines_pkey"),
    )
