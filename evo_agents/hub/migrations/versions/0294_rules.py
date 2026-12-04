"""The rules: what an agent must do or never do, said once by the person who corrected it, kept as revisions.

Revision ID: 0294
Revises: 0293
Create Date: 2026-12-04

Plan corrections-reach-every-run, step 1. The names below are copies of ``evo_agents.hub.rules`` and
``evo_agents.hub.tables.areas.rules`` as of this revision, never imports, so a later change to them takes a new
revision.

rules holds one row per rule: its id (the code R-<id>), its scope (personal with its person and no project; project
with its project; repo with its project, a repo name and maybe a path), its source (SOURCES) and a reference into it,
the memory it was made from (NULL once that memory row is gone), who made it, its newest revision (1 and up) and when.
rule_revisions holds every revision, which the hub only inserts: the content (1 to MAX_CONTENT_CHARS, not blank), the
status (STATUSES), the label (a JSON object), the writer's note (1 to MAX_NOTE_CHARS, or NULL), who wrote it and when.
rule_recurrences holds each time a correction said an active rule again: its number in the rule, the evidence (1 to
MAX_EVIDENCE_CHARS), where it was read (RECURRENCE_SOURCES) and who recorded it. A project's rules go with the project;
a person a row names is not deleted under it. No older table changes, and this revision finds no row to fill.

Going back drops the three tables, with every rule.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0294"
down_revision = "0293"
branch_labels = None
depends_on = None

SCOPES = ("personal", "project", "repo")  # evo_agents.hub.rules.SCOPES
STATUSES = ("proposed", "active", "retired")  # evo_agents.hub.rules.STATUSES
SOURCES = ("manual", "memory", "run", "chat", "session", "curator")  # evo_agents.hub.rules.SOURCES
RECURRENCE_SOURCES = ("run", "chat", "session", "curator")  # evo_agents.hub.rules.RECURRENCE_SOURCES
MAX_CONTENT_CHARS = 4000  # evo_agents.hub.rules.MAX_CONTENT_CHARS
MAX_NOTE_CHARS = 1000  # evo_agents.hub.rules.MAX_NOTE_CHARS
MAX_EVIDENCE_CHARS = 1000  # evo_agents.hub.rules.MAX_EVIDENCE_CHARS
MAX_SOURCE_REF_CHARS = 500  # evo_agents.hub.rules.MAX_SOURCE_REF_CHARS
MAX_REPO_CHARS = 200  # evo_agents.hub.rules.MAX_REPO_CHARS
MAX_PATH_CHARS = 500  # evo_agents.hub.rules.MAX_PATH_CHARS

col = sa.column


def _key(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{table}_{column}_fkey")


def _said(name: str, most: int):
    """``name`` holds 1 to ``most`` characters, and not only blanks."""
    return sa.func.char_length(sa.func.btrim(col(name))).between(1, most)


def _rules() -> None:
    scope = col("scope")
    personal = sa.and_(scope == "personal", col("owner_id").is_not(None), col("project_id").is_(None))
    project = sa.and_(scope == "project", col("owner_id").is_(None), col("project_id").is_not(None))
    repo = sa.and_(scope == "repo", col("owner_id").is_(None), col("project_id").is_not(None), col("repo").is_not(None))
    op.create_table(
        "rules",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("owner_id", sa.BigInteger(), nullable=True),
        sa.Column("repo", sa.Text(), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("memory_id", sa.BigInteger(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("rules", "project_id", "projects", "CASCADE"),
        _key("rules", "owner_id", "users", "RESTRICT"),
        _key("rules", "memory_id", "memories", ondelete="SET NULL"),
        _key("rules", "created_by", "users", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="rules_pkey"),
        sa.CheckConstraint(
            sa.and_(
                sa.or_(personal, project, repo),
                (scope == "repo") == col("repo").is_not(None),
                col("path").is_(None) | (scope == "repo"),
                sa.func.char_length(col("repo")).between(1, MAX_REPO_CHARS),
                sa.func.char_length(col("path")).between(1, MAX_PATH_CHARS),
                col("source").in_(SOURCES),
                sa.func.char_length(col("source_ref")).between(1, MAX_SOURCE_REF_CHARS),
                col("revision") >= 1,
            ),
            name="rules_check",
        ),
    )
    op.create_index("rules_project_idx", "rules", ["project_id"], postgresql_where=col("project_id").is_not(None))
    op.create_index("rules_owner_idx", "rules", ["owner_id"], postgresql_where=col("owner_id").is_not(None))


def _revisions() -> None:
    name = "rule_revisions"
    op.create_table(
        name,
        sa.Column("rule_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("label", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key(name, "rule_id", "rules", "CASCADE"),
        _key(name, "created_by", "users", "RESTRICT"),
        sa.PrimaryKeyConstraint("rule_id", "revision", name=f"{name}_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("revision") >= 1,
                _said("content", MAX_CONTENT_CHARS),
                col("status").in_(STATUSES),
                sa.func.jsonb_typeof(col("label")) == "object",
                _said("note", MAX_NOTE_CHARS),
            ),
            name=f"{name}_check",
        ),
    )


def _recurrences() -> None:
    name = "rule_recurrences"
    op.create_table(
        name,
        sa.Column("rule_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key(name, "rule_id", "rules", "CASCADE"),
        _key(name, "created_by", "users", "RESTRICT"),
        sa.PrimaryKeyConstraint("rule_id", "number", name=f"{name}_pkey"),
        sa.CheckConstraint(
            sa.and_(
                col("number") >= 1,
                _said("evidence", MAX_EVIDENCE_CHARS),
                col("source").in_(RECURRENCE_SOURCES),
                sa.func.char_length(col("source_ref")).between(1, MAX_SOURCE_REF_CHARS),
            ),
            name=f"{name}_check",
        ),
    )


def upgrade() -> None:
    _rules()
    _revisions()
    _recurrences()


def downgrade() -> None:
    op.drop_table("rule_recurrences")
    op.drop_table("rule_revisions")
    op.drop_index("rules_owner_idx", table_name="rules")
    op.drop_index("rules_project_idx", table_name="rules")
    op.drop_table("rules")
