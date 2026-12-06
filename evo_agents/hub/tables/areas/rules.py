"""Tables of rules, their revisions, recurrences and loads into runs."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    column,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, id_column, stamp


def rule_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    rules = Table(
        "rules",
        metadata,
        id_column(),
        Column("scope", Text, nullable=False),
        Column("project_id", BigInteger),
        Column("owner_id", BigInteger),
        Column("repo", Text),
        Column("path", Text),
        Column("source", Text, nullable=False),
        Column("source_ref", Text),
        Column("memory_id", BigInteger),
        Column("revision", Integer, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("asked_of", BigInteger),
        Column("evidence", Text),
        Column("seen_in", BigInteger),
        fkey("rules", "project_id", "projects", ondelete="CASCADE"),
        fkey("rules", "owner_id", "users", ondelete="RESTRICT"),
        fkey("rules", "memory_id", "memories", ondelete="SET NULL"),
        fkey("rules", "created_by", "users", ondelete="RESTRICT"),
        fkey("rules", "asked_of", "users", ondelete="SET NULL"),
        fkey("rules", "seen_in", "projects", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="rules_pkey"),
    )
    Index("rules_project_idx", rules.c.project_id, postgresql_where=rules.c.project_id.is_not(None))
    Index("rules_owner_idx", rules.c.owner_id, postgresql_where=rules.c.owner_id.is_not(None))
    name = "rule_revisions"
    revisions = Table(
        name,
        metadata,
        Column("rule_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("content", Text, nullable=False),
        Column("status", Text, nullable=False),
        Column("label", JSONB, nullable=False),
        Column("note", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        fkey(name, "rule_id", "rules", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("rule_id", "revision", name="rule_revisions_pkey"),
    )
    name = "rule_recurrences"
    recurrences = Table(
        name,
        metadata,
        Column("rule_id", BigInteger, nullable=False),
        Column("number", Integer, nullable=False),
        Column("evidence", Text, nullable=False),
        Column("source", Text, nullable=False),
        Column("source_ref", Text),
        Column("created_by", BigInteger),
        stamp("created_at"),
        Column("project_id", BigInteger),
        fkey(name, "rule_id", "rules", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        fkey(name, "project_id", "projects", ondelete="SET NULL"),
        PrimaryKeyConstraint("rule_id", "number", name="rule_recurrences_pkey"),
    )
    return rules, revisions, recurrences


OUTCOMES = ("loaded", "cut")


def loads_table(metadata: MetaData) -> Table:
    name = "rule_loads"
    loads = Table(
        name,
        metadata,
        Column("run_id", BigInteger, nullable=False),
        Column("rule_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("outcome", Text, nullable=False),
        stamp("loaded_at"),
        fkey(name, "run_id", "runs", ondelete="CASCADE"),
        fkey(name, "rule_id", "rules", ondelete="CASCADE"),
        PrimaryKeyConstraint("run_id", "rule_id", name=f"{name}_pkey"),
        CheckConstraint(column("outcome").in_(OUTCOMES), name=f"{name}_outcome_check"),
    )
    Index(f"{name}_rule_idx", loads.c.rule_id, loads.c.loaded_at)
    return loads
