"""Tables of the pull requests that name a Curator finding as fixed, and the hub's read of each repo's pull requests."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)

from evo_agents.hub.tables.columns import id_column, stamp


def finding_fix_tables(metadata: MetaData) -> tuple[Table, Table]:
    fixes = Table(
        "finding_fixes",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("finding_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("number", Integer, nullable=False),
        Column("url", Text),
        Column("merge_sha", Text),
        Column("merged_at", DateTime(timezone=True), nullable=False),
        stamp("created_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="finding_fixes_project_id_fkey"),
        ForeignKeyConstraint(["finding_id"], ["findings.id"], ondelete="CASCADE", name="finding_fixes_finding_id_fkey"),
        PrimaryKeyConstraint("id", name="finding_fixes_pkey"),
        UniqueConstraint("finding_id", "repo", "number", name="finding_fixes_pull_key"),
        Index("finding_fixes_project_idx", "project_id", "finding_id"),
    )
    reads = Table(
        "finding_fix_reads",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("read_until", DateTime(timezone=True), nullable=False),
        stamp("read_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="finding_fix_reads_project_id_fkey"
        ),
        PrimaryKeyConstraint("project_id", "repo", name="finding_fix_reads_pkey"),
    )
    return fixes, reads
