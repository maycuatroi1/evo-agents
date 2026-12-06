"""Ledger of the confirmed answers each run's prompt carried."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    column,
    func,
)

SOURCES = ("decision", "memory")


def loads_table(metadata: MetaData) -> Table:
    name = "context_answer_loads"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("run_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("source", Text, nullable=False),
        Column("source_id", BigInteger, nullable=False),
        Column("scope_key", Text, nullable=False),
        Column("loaded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name=f"{name}_run_id_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("run_id", "source", "source_id", name=f"{name}_key"),
        CheckConstraint(column("source").in_(SOURCES), name=f"{name}_source_check"),
        Index(f"{name}_project_idx", "project_id", "loaded_at"),
    )
