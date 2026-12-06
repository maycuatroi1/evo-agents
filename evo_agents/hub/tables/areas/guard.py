"""Tables of the core plugin guard: private terms and the public repos they must not reach."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    func,
)


def _list(metadata: MetaData, name: str, value: str) -> Table:
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column(value, Text, nullable=False),
        *([Column("words", Text, nullable=False)] if value == "term" else []),
        Column("note", Text, nullable=True),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        *([Column("language", Text, nullable=True)] if value == "pattern" else []),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name=f"{name}_created_by_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "words" if value == "term" else value, name=f"{name}_key"),
    )


def guard_tables(metadata: MetaData) -> tuple[Table, Table]:
    return _list(metadata, "guard_terms", "term"), _list(metadata, "guard_targets", "pattern")
