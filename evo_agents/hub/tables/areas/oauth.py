"""Tables of the grants the hub gives OAuth clients for /mcp, and their codes, access and refresh tokens."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
)

from evo_agents.hub.tables.columns import fkey, id_column, stamp, when


def oauth_tables(metadata: MetaData) -> tuple[Table, Table]:
    grants = Table(
        "oauth_grants",
        metadata,
        Column("token_id", BigInteger, nullable=False),
        Column("client_id", Text, nullable=False),
        Column("client_name", Text, nullable=False),
        Column("sink", Text, nullable=False),
        Column("resource", Text, nullable=False),
        Column("redirect_uri", Text, nullable=False),
        Column("code_challenge", Text, nullable=False),
        stamp("created_at"),
        PrimaryKeyConstraint("token_id", name="oauth_grants_pkey"),
        fkey("oauth_grants", "token_id", "tokens", ondelete="CASCADE"),
    )
    secrets = Table(
        "oauth_secrets",
        metadata,
        id_column(),
        Column("token_id", BigInteger, nullable=False),
        Column("use", Text, nullable=False),
        Column("token_hash", Text, nullable=False),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        when("spent_at"),
        stamp("created_at"),
        PrimaryKeyConstraint("id", name="oauth_secrets_pkey"),
        UniqueConstraint("token_hash", name="oauth_secrets_token_hash_key"),
        fkey("oauth_secrets", "token_id", "oauth_grants", ondelete="CASCADE", field="token_id"),
        Index("oauth_secrets_token_id_idx", "token_id"),
    )
    return grants, secrets
