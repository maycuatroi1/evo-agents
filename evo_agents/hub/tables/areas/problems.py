"""Tables of a project's problems and their revisions."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp


def problem_tables(metadata: MetaData) -> tuple[Table, Table]:
    problems = Table(
        "problems",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("revision", Integer, nullable=False),
        stamp("created_at"),
        fkey("problems", "project_id", "projects", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="problems_pkey"),
        UniqueConstraint("project_id", "number", name="problems_number_key"),
    )
    name = "problem_revisions"
    revisions = Table(
        name,
        metadata,
        Column("problem_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("statement", Text, nullable=False),
        Column("who", Text, nullable=False),
        Column("when", Text, nullable=False),
        Column("workaround", Text, nullable=False),
        Column("metric", JSONB(none_as_null=True)),
        Column("rank", Integer, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("status", Text, nullable=False),
        Column("close_reason", Text),
        Column("note", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        fkey(name, "problem_id", "problems", ondelete="CASCADE"),
        fkey(name, "owner_id", "users", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("problem_id", "revision", name="problem_revisions_pkey"),
    )
    return problems, revisions


def evidence_table(metadata: MetaData) -> Table:
    name = "problem_evidence"
    table = Table(
        name,
        metadata,
        Column("problem_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("source_kind", Text, nullable=False),
        Column("source_uri", Text, nullable=False),
        Column("locator", Text),
        Column("speaker", Text),
        Column("excerpt", Text, nullable=False),
        Column("signal", Text, nullable=False),
        Column("label", Text, nullable=False),
        Column("added_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("confirmed_by", BigInteger),
        Column("confirmed_at", DateTime(timezone=True)),
        Column("proposal_id", BigInteger),
        fkey(name, "problem_id", "problems", ondelete="CASCADE"),
        fkey(name, "added_by", "users", ondelete="RESTRICT"),
        fkey(name, "confirmed_by", "users", ondelete="RESTRICT"),
        fkey(name, "proposal_id", "builder_proposals", ondelete="SET NULL"),
        PrimaryKeyConstraint("problem_id", "number", name="problem_evidence_pkey"),
    )
    Index(f"{name}_proposal_idx", table.c.proposal_id, postgresql_where=table.c.proposal_id.is_not(None))
    return table
