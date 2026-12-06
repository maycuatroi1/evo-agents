"""Tables of hub settings, @builder proposals and project autonomy policies."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

KINDS = ("branding", "features")
PROPOSAL_KINDS = (
    "branding",
    "features",
    "plugin_config",
    "agent",
    "policy",
    "problem",
    "goal",
    "opportunity",
    "plugin",
    "plugin_install",
    "plugin_listing",
    "system",
)
PROPOSAL_STATES = ("pending", "applied", "rejected", "failed", "rolled_back")


def settings_table(metadata: MetaData) -> Table:
    return Table(
        "hub_settings",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("kind", Text, nullable=False),
        Column("project_id", BigInteger),
        Column("version", Integer, nullable=False),
        Column("values", JSONB, nullable=False, server_default="{}"),
        Column("rolled_back_to", Integer),
        Column("changed_by", BigInteger, nullable=False),
        Column("changed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="hub_settings_project_id_fkey"),
        ForeignKeyConstraint(["changed_by"], ["users.id"], ondelete="RESTRICT", name="hub_settings_changed_by_fkey"),
        PrimaryKeyConstraint("id", name="hub_settings_pkey"),
        UniqueConstraint(
            "kind", "project_id", "version", name="hub_settings_version_key", postgresql_nulls_not_distinct=True
        ),
    )


def _proposal_key(column: str, table: str, *, ondelete: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint([column], [f"{table}.id"], ondelete=ondelete, name=f"builder_proposals_{column}_fkey")


def proposals_table(metadata: MetaData) -> Table:
    return Table(
        "builder_proposals",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("chat_id", BigInteger),
        Column("thread_root_id", BigInteger),
        Column("message_id", BigInteger),
        Column("kind", Text, nullable=False),
        Column("target", JSONB, nullable=False, server_default="{}"),
        Column("change", JSONB, nullable=False),
        Column("summary", Text, nullable=False),
        Column("base_version", Integer, nullable=False),
        Column("state", Text, nullable=False, server_default="pending"),
        Column("proposed_by", BigInteger, nullable=False),
        Column("proposed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("decided_by", BigInteger),
        Column("decided_at", DateTime(timezone=True)),
        Column("applied_version", Integer),
        Column("rollback_version", Integer),
        Column("error", Text),
        Column("opened_run_id", BigInteger),
        Column("outcome", Text),
        _proposal_key("project_id", "projects", ondelete="RESTRICT"),
        _proposal_key("run_id", "runs", ondelete="SET NULL"),
        _proposal_key("opened_run_id", "runs", ondelete="SET NULL"),
        _proposal_key("chat_id", "chats", ondelete="SET NULL"),
        _proposal_key("thread_root_id", "chat_messages", ondelete="SET NULL"),
        _proposal_key("message_id", "chat_messages", ondelete="SET NULL"),
        _proposal_key("proposed_by", "users", ondelete="RESTRICT"),
        _proposal_key("decided_by", "users", ondelete="RESTRICT"),
        PrimaryKeyConstraint("id", name="builder_proposals_pkey"),
        Index("builder_proposals_project_idx", "project_id", "id"),
        Index("builder_proposals_run_idx", "run_id"),
    )


def policies_table(metadata: MetaData) -> Table:
    return Table(
        "autonomy_policies",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("body", JSONB, nullable=False, server_default="{}"),
        Column("note", Text),
        Column("created_by", BigInteger, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="autonomy_policies_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="RESTRICT", name="autonomy_policies_created_by_fkey"
        ),
        PrimaryKeyConstraint("project_id", "revision", name="autonomy_policies_pkey"),
    )


def settings_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    return settings_table(metadata), proposals_table(metadata), policies_table(metadata)
