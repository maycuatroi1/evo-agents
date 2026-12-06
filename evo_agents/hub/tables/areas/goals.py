"""Tables of a project's goals and their revisions."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    ForeignKeyConstraint,
    Identity,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    column,
    or_,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp


def goal_tables(metadata: MetaData) -> tuple[Table, Table]:
    goals = Table(
        "goals",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("alias", Text),
        Column("revision", Integer, nullable=False),
        stamp("created_at"),
        fkey("goals", "project_id", "projects", ondelete="CASCADE"),
        PrimaryKeyConstraint("id", name="goals_pkey"),
        UniqueConstraint("project_id", "number", name="goals_number_key"),
        UniqueConstraint("project_id", "alias", name="goals_alias_key"),
    )
    name = "goal_revisions"
    revisions = Table(
        name,
        metadata,
        Column("goal_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("statement", Text, nullable=False),
        Column("metric", JSONB(none_as_null=True)),
        Column("deadline", Date),
        Column("canvas_id", BigInteger),
        Column("problem_id", BigInteger),
        Column("opportunity_id", BigInteger),
        Column("srs_document_id", BigInteger),
        Column("srs_heading", Text),
        Column("rank", Integer, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("status", Text, nullable=False),
        Column("close_reason", Text),
        Column("note", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        fkey(name, "goal_id", "goals", ondelete="CASCADE"),
        fkey(name, "canvas_id", "canvas_canvases", ondelete="RESTRICT"),
        # NO ACTION, checked at the end of the statement: a project's goals and problems go with it in one delete.
        ForeignKeyConstraint(["problem_id"], ["problems.id"], name=f"{name}_problem_id_fkey"),
        ForeignKeyConstraint(["opportunity_id"], ["opportunities.id"], name=f"{name}_opportunity_id_fkey"),
        CheckConstraint(
            or_(column("problem_id").is_(None), column("opportunity_id").is_(None)), name=f"{name}_one_answer_check"
        ),
        ForeignKeyConstraint(["srs_document_id"], ["srs_documents.id"], name=f"{name}_srs_document_id_fkey"),
        CheckConstraint(
            or_(column("srs_heading").is_(None), column("srs_document_id").is_not(None)),
            name=f"{name}_srs_heading_check",
        ),
        fkey(name, "owner_id", "users", ondelete="RESTRICT"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("goal_id", "revision", name="goal_revisions_pkey"),
    )
    return goals, revisions
