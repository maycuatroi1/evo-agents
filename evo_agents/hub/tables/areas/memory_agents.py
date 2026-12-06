"""Agents' memory columns and the provenance of memory revisions, added to memories and memory_revisions."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, ForeignKeyConstraint, Index, Integer, SmallInteger, Table

SHARED = ("project", "reference")
OWNED = ("user", "feedback")
UPKEEP = ("read_at", "archived_at", "stale_at")


def memory_agent_tables(memories: Table, memory_revisions: Table) -> None:
    memories.append_column(Column("profile_id", BigInteger))
    for stamp in UPKEEP:
        memories.append_column(Column(stamp, DateTime(timezone=True)))
    memories.append_column(Column("promoted_at", DateTime(timezone=True)))
    memories.append_column(Column("promoted_into", BigInteger))
    memories.append_constraint(
        ForeignKeyConstraint(
            ["promoted_into"], ["memories.id"], ondelete="SET NULL", name="memories_promoted_into_fkey"
        )
    )
    memories.append_constraint(
        ForeignKeyConstraint(
            ["profile_id"], ["agent_profiles.id"], ondelete="RESTRICT", name="memories_profile_id_fkey"
        )
    )
    m = memories.c
    shared = (m.scope == "project") & m.profile_id.is_(None)
    Index(
        "memories_shared_key",
        m.project_id,
        m.location,
        m.name,
        unique=True,
        postgresql_where=shared & m.type.in_(SHARED),
    )
    Index(
        "memories_owned_key",
        m.owner_id,
        m.project_id,
        m.location,
        m.name,
        unique=True,
        postgresql_where=shared & m.type.in_(OWNED),
    )
    Index(
        "memories_agent_key", m.profile_id, m.location, m.name, unique=True, postgresql_where=m.profile_id.isnot(None)
    )
    for name, kind in (
        ("run_id", BigInteger),
        ("profile_id", BigInteger),
        ("profile_version", Integer),
        ("origin_id", BigInteger),
        ("hop", SmallInteger),
        ("chat_id", BigInteger),
        ("chat_message_id", BigInteger),
        ("proposal_id", BigInteger),
    ):
        memory_revisions.append_column(Column(name, kind))
    memory_revisions.append_constraint(
        ForeignKeyConstraint(
            ["profile_id", "profile_version"],
            ["agent_profile_versions.profile_id", "agent_profile_versions.version"],
            ondelete="RESTRICT",
            name="memory_revisions_profile_fkey",
        )
    )
    memory_revisions.append_constraint(
        ForeignKeyConstraint(["origin_id"], ["users.id"], ondelete="RESTRICT", name="memory_revisions_origin_id_fkey")
    )
    r = memory_revisions.c
    Index("memory_revisions_run_idx", r.run_id, r.memory_id, postgresql_where=r.run_id.isnot(None))
