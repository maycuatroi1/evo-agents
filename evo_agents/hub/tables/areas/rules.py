"""The tables of the rules (0291, plan corrections-reach-every-run), which ``evo_agents.hub.tables.core`` adds to its
metadata and exposes as its own attributes (``tables.rules``, ``tables.rule_revisions``, ``tables.rule_recurrences``):
queries name them there.

rules holds one row per rule (``evo_agents.hub.rules``): its id (the code R-<id>, never given again, since a rule is
retired and never deleted), its scope (personal with the person it is of, project or repo with the project, and the
repo and path of a rule of a repo), where it came from (``source`` and ``source_ref``), the feedback memory it was made
from while that memory exists, who made it and its newest revision. A rule proposed from a correction (0294) names
the person it is shown to, the words of the correction and the project it was read in. A project's rules go with the
project.

rule_revisions holds every revision of each rule, never changed: the content, the status, the label, the writer's
note, who wrote it and when. A rule is its newest revision (``rules.revision``).

rule_recurrences holds each time a correction said an active rule again, numbered within the rule: the words of the
correction as evidence, where they were read, in which project (0294) and who recorded it (NULL for the hub itself).

rule_loads (0293) holds, for each run whose prompt got the block of active rules, each rule of its scope: the revision
read and whether it was ``loaded`` or ``cut`` by the block's budget (``evo_agents.hub.server.context_rules``), once per
run and rule.
"""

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
        Column("asked_of", BigInteger),  # 0294: the person a proposed rule is shown to, who made the correction
        Column("evidence", Text),  # 0294: the words of that correction
        Column("seen_in", BigInteger),  # 0294: the project the correction was read in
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
        Column("project_id", BigInteger),  # 0294: the project the correction was read in
        fkey(name, "rule_id", "rules", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="RESTRICT"),
        fkey(name, "project_id", "projects", ondelete="SET NULL"),
        PrimaryKeyConstraint("rule_id", "number", name="rule_recurrences_pkey"),
    )
    return rules, revisions, recurrences


OUTCOMES = ("loaded", "cut")  # evo_agents.hub.rules.LOAD_OUTCOMES


def loads_table(metadata: MetaData) -> Table:
    """rule_loads, added to ``metadata`` (0293)."""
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
