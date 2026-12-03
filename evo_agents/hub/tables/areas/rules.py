"""The tables of the rules (0285, plan corrections-reach-every-run), which ``evo_agents.hub.tables.core`` adds to its
metadata and exposes as its own attributes (``tables.rules``, ``tables.rule_revisions``, ``tables.rule_recurrences``):
queries name them there.

rules holds one row per rule (``evo_agents.hub.rules``): its id (the code R-<id>, never given again, since a rule is
retired and never deleted), its scope (personal with the person it is of, project or repo with the project, and the
repo and path of a rule of a repo), where it came from (``source`` and ``source_ref``), the feedback memory it was made
from while that memory exists, who made it and its newest revision. A project's rules go with the project.

rule_revisions holds every revision of each rule, never changed: the content, the status, the label, the writer's
note, who wrote it and when. A rule is its newest revision (``rules.revision``).

rule_recurrences holds each time a correction said an active rule again, numbered within the rule: the words of the
correction as evidence, where they were read and who recorded it (NULL for the hub itself).
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Index, Integer, MetaData, PrimaryKeyConstraint, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, id_column, stamp


def rule_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    """(rules, rule_revisions, rule_recurrences), added to ``metadata``."""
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
        fkey("rules", "project_id", "projects", ondelete="CASCADE"),
        fkey("rules", "owner_id", "users", ondelete="RESTRICT"),
        fkey("rules", "memory_id", "memories", ondelete="SET NULL"),
        fkey("rules", "created_by", "users", ondelete="RESTRICT"),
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
        fkey(name, "rule_id", "rules", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("rule_id", "number", name="rule_recurrences_pkey"),
    )
    return rules, revisions, recurrences
