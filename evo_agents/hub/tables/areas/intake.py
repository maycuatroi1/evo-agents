"""Table of a project's intakes."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Identity,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey


def intake_table(metadata: MetaData) -> Table:
    name = "intakes"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("requested_by", BigInteger, nullable=False),
        Column("sources", JSONB, nullable=False),
        Column("note", Text),
        Column("status", Text, nullable=False, server_default="open"),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("result", JSONB),
        Column("outcome", JSONB),
        Column("put_by", BigInteger),
        Column("done_at", DateTime(timezone=True)),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "requested_by", "users", ondelete="RESTRICT"),
        fkey(name, "put_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="intakes_pkey"),
        UniqueConstraint("project_id", "number", name="intakes_number_key"),
    )
