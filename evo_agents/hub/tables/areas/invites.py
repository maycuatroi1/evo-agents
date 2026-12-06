"""Table of the hub's invite links."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    func,
)

from evo_agents.hub.tables.columns import when

KINDS = ("join", "register")


def invite_tables(metadata: MetaData) -> Table:
    return Table(
        "invites",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("kind", Text, nullable=False),
        Column("project_id", BigInteger),
        Column("role", Text),
        Column("max_level", Text),
        Column("for_login", Text),
        Column("token_hash", Text, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        when("accepted_at"),
        Column("accepted_by", BigInteger),
        when("revoked_at"),
        Column("revoked_by", BigInteger),
        when("used_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="invites_project_id_fkey"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="invites_created_by_fkey"),
        ForeignKeyConstraint(["accepted_by"], ["users.id"], ondelete="RESTRICT", name="invites_accepted_by_fkey"),
        ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="RESTRICT", name="invites_revoked_by_fkey"),
        PrimaryKeyConstraint("id", name="invites_pkey"),
        UniqueConstraint("token_hash", name="invites_token_hash_key"),
        Index("invites_accepted_by_idx", "accepted_by"),
    )
