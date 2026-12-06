"""Tables of first-party apps that sign their own users in, and the identities they map to members."""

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
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp


def app_session_tables(metadata: MetaData) -> tuple[Table, Table]:
    apps = Table(
        "auth_apps",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("name", Text, nullable=False),
        Column("sealed_secret", JSONB, nullable=False),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("revoked_at", DateTime(timezone=True)),
        PrimaryKeyConstraint("id", name="auth_apps_pkey"),
        UniqueConstraint("name", name="auth_apps_name_key"),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="auth_apps_created_by_fkey"),
    )
    identities = Table(
        "app_identities",
        metadata,
        Column("app_id", BigInteger, nullable=False),
        Column("subject", Text, nullable=False),
        Column("user_id", BigInteger, nullable=False),
        stamp("created_at"),
        PrimaryKeyConstraint("app_id", "subject", name="app_identities_pkey"),
        ForeignKeyConstraint(["app_id"], ["auth_apps.id"], ondelete="CASCADE", name="app_identities_app_id_fkey"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="app_identities_user_id_fkey"),
        Index("app_identities_user_id_idx", "user_id"),
    )
    return apps, identities
