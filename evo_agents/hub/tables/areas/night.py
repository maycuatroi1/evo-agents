"""Tables of the night shift: charters and schedules."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp


def night_tables(metadata: MetaData) -> tuple[Table, Table]:
    charters = Table(
        "charters",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("body", JSONB, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="charters_created_by_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="charters_project_id_fkey"),
        PrimaryKeyConstraint("project_id", "revision", name="charters_pkey"),
    )
    schedules = Table(
        "schedules",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        stamp("created_at"),
        stamp("updated_at"),
        Column("paused_at", DateTime(timezone=True)),
        Column("paused_by", BigInteger),
        Column("pause_reason", Text),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="schedules_owner_id_fkey"),
        ForeignKeyConstraint(["paused_by"], ["users.id"], ondelete="RESTRICT", name="schedules_paused_by_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="schedules_project_id_fkey"),
        PrimaryKeyConstraint("id", name="schedules_pkey"),
        UniqueConstraint("project_id", "kind", name="schedules_project_id_kind_key"),
    )
    return charters, schedules
