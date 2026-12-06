"""Tables of a project's opportunities, their revisions, the problems they answer and their evidence."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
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
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp


def opportunity_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    opportunities = Table(
        "opportunities",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("revision", Integer, nullable=False),
        stamp("created_at"),
        fkey("opportunities", "project_id", "projects", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="opportunities_pkey"),
        UniqueConstraint("project_id", "number", name="opportunities_number_key"),
    )
    name = "opportunity_revisions"
    revisions = Table(
        name,
        metadata,
        Column("opportunity_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("statement", Text, nullable=False),
        Column("beneficiary", Text, nullable=False),
        Column("leverage", Text, nullable=False),
        Column("window_until", Date),
        Column("window_note", Text),
        Column("metric", JSONB(none_as_null=True)),
        Column("rank", Integer, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("status", Text, nullable=False),
        Column("close_reason", Text),
        Column("note", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        fkey(name, "opportunity_id", "opportunities", ondelete="CASCADE"),
        fkey(name, "owner_id", "users", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("opportunity_id", "revision", name="opportunity_revisions_pkey"),
    )
    name = "opportunity_answers"
    answers = Table(
        name,
        metadata,
        Column("opportunity_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("position", Integer, nullable=False),
        Column("problem_id", BigInteger, nullable=False),
        ForeignKeyConstraint(
            ["opportunity_id", "revision"],
            ["opportunity_revisions.opportunity_id", "opportunity_revisions.revision"],
            ondelete="CASCADE",
            name=f"{name}_revision_fkey",
        ),
        fkey(name, "problem_id", "problems", ondelete="CASCADE"),
        PrimaryKeyConstraint("opportunity_id", "revision", "position", name=f"{name}_pkey"),
        UniqueConstraint("opportunity_id", "revision", "problem_id", name=f"{name}_problem_key"),
    )
    Index(f"{name}_problem_idx", answers.c.problem_id)
    return opportunities, revisions, answers


def evidence_table(metadata: MetaData) -> Table:
    name = "opportunity_evidence"
    table = Table(
        name,
        metadata,
        Column("opportunity_id", BigInteger, nullable=False),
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
        fkey(name, "opportunity_id", "opportunities", ondelete="CASCADE"),
        fkey(name, "added_by", "users", ondelete="RESTRICT"),
        fkey(name, "confirmed_by", "users", ondelete="RESTRICT"),
        fkey(name, "proposal_id", "builder_proposals", ondelete="SET NULL"),
        PrimaryKeyConstraint("opportunity_id", "number", name=f"{name}_pkey"),
    )
    Index(f"{name}_proposal_idx", table.c.proposal_id, postgresql_where=table.c.proposal_id.is_not(None))
    return table
