"""Tables of the plugin market: sources, trusted publishers and install requests."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp, when

REQUEST_STATES = ("open", "installed", "declined")


def _user(table: str, column: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint([column], ["users.id"], ondelete="RESTRICT", name=f"{table}_{column}_fkey")


def market_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    sources = Table(
        "market_sources",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("repo", Text, nullable=False),
        Column("ref", Text, nullable=False, server_default="main"),
        Column("path", Text, nullable=False, server_default="market.json"),
        Column("token", JSONB),
        Column("builtin", Boolean, nullable=False, server_default=false()),
        Column("added_by", BigInteger),
        stamp("added_at"),
        when("fetched_at"),
        Column("fetched_sha", Text),
        Column("etag", Text),
        Column("last_error", Text),
        Column("index", JSONB),
        Column("releases", JSONB, nullable=False, server_default="{}"),
        _user("market_sources", "added_by"),
        PrimaryKeyConstraint("id", name="market_sources_pkey"),
        UniqueConstraint("repo", "ref", "path", name="market_sources_repo_ref_path_key"),
    )
    Index("market_sources_builtin_key", sources.c.builtin, unique=True, postgresql_where=sources.c.builtin)
    publishers = Table(
        "plugin_publishers",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("publisher", Text, nullable=False),
        Column("signer", Text, nullable=False),
        Column("added_by", BigInteger, nullable=False),
        stamp("added_at"),
        Column("removed_by", BigInteger),
        when("removed_at"),
        Column("note", Text),
        _user("plugin_publishers", "added_by"),
        _user("plugin_publishers", "removed_by"),
        PrimaryKeyConstraint("id", name="plugin_publishers_pkey"),
    )
    p = publishers.c
    Index("plugin_publishers_signer_key", p.publisher, p.signer, unique=True, postgresql_where=p.removed_at.is_(None))
    requests = Table(
        "market_install_requests",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("source_id", BigInteger, nullable=False),
        Column("plugin", Text, nullable=False),
        Column("requested_by", BigInteger, nullable=False),
        stamp("requested_at"),
        Column("state", Text, nullable=False, server_default="open"),
        Column("decided_by", BigInteger),
        when("decided_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="market_install_requests_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["source_id"], ["market_sources.id"], ondelete="CASCADE", name="market_install_requests_source_id_fkey"
        ),
        _user("market_install_requests", "requested_by"),
        _user("market_install_requests", "decided_by"),
        PrimaryKeyConstraint("id", name="market_install_requests_pkey"),
    )
    r = requests.c
    Index(
        "market_install_requests_open_key",
        r.project_id,
        r.source_id,
        r.plugin,
        unique=True,
        postgresql_where=r.state == "open",
    )
    return sources, publishers, requests
