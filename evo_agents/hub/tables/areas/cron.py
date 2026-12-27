"""Tables of a project's cron jobs, their fires and the offers agents make in chat threads."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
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
    false,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import fkey, stamp, when

KINDS = ("agent", "plan", "command")
OUTCOMES = ("started", "busy", "missed", "refused", "quiet")
OFFER_STATES = ("open", "created", "dismissed", "expired")
NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"


def _jobs(metadata: MetaData) -> Table:
    name = "cron_jobs"
    return Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("cron", Text, nullable=False),
        Column("timezone", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("profile_id", BigInteger),
        Column("chat_id", BigInteger),
        Column("prompt", Text),
        Column("plan_id", Text),
        Column("command", Text),
        Column("repo", Text),
        Column("timeout_minutes", Integer),
        Column("owner_id", BigInteger, nullable=False),
        Column("revision", Integer, nullable=False, server_default="1"),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        when("paused_at"),
        Column("paused_by", BigInteger),
        Column("paused_reason", Text),
        when("resumed_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "profile_id", "agent_profiles", ondelete="SET NULL"),
        fkey(name, "chat_id", "chats", ondelete="SET NULL"),
        fkey(name, "owner_id", "users", ondelete="CASCADE"),
        fkey(name, "updated_by", "users", ondelete="SET NULL"),
        fkey(name, "paused_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "name", name=f"{name}_project_id_name_key"),
    )


def _fires(metadata: MetaData) -> Table:
    name = "cron_fires"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("job_id", BigInteger, nullable=False),
        Column("scheduled_for", DateTime(timezone=True), nullable=False),
        Column("manual", Boolean, nullable=False, server_default=false()),
        Column("actor_id", BigInteger),
        Column("hook", Boolean, nullable=False, server_default=false()),
        Column("outcome", Text),
        Column("reason", Text),
        Column("run_id", BigInteger),
        stamp("created_at"),
        when("handled_at"),
        fkey(name, "job_id", "cron_jobs", ondelete="CASCADE"),
        fkey(name, "actor_id", "users", ondelete="SET NULL"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("job_id", "scheduled_for", name=f"{name}_job_id_scheduled_for_key"),
    )
    Index(f"{name}_pending_idx", table.c.id, postgresql_where=table.c.outcome.is_(None))
    return table


def _offers(metadata: MetaData) -> Table:
    name = "cron_offers"
    table = Table(
        name,
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("chat_id", BigInteger, nullable=False),
        Column("root_id", BigInteger, nullable=False),
        Column("message_id", BigInteger),
        Column("run_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("name", Text, nullable=False),
        Column("cron", Text, nullable=False),
        Column("timezone", Text, nullable=False),
        Column("prompt", Text, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("job_id", BigInteger),
        Column("decided_by", BigInteger),
        when("decided_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        stamp("created_at"),
        fkey(name, "project_id", "projects", ondelete="CASCADE"),
        fkey(name, "chat_id", "chats", ondelete="CASCADE"),
        fkey(name, "root_id", "chat_messages", ondelete="CASCADE"),
        fkey(name, "message_id", "chat_messages", ondelete="SET NULL"),
        fkey(name, "run_id", "runs", ondelete="SET NULL"),
        fkey(name, "profile_id", "agent_profiles", ondelete="SET NULL"),
        fkey(name, "job_id", "cron_jobs", ondelete="SET NULL"),
        fkey(name, "decided_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
    )
    Index(f"{name}_open_key", table.c.chat_id, table.c.root_id, unique=True, postgresql_where=table.c.state == "open")
    Index(f"{name}_message_idx", table.c.message_id)
    return table


def _hooks(metadata: MetaData) -> Table:
    name = "cron_hooks"
    return Table(
        name,
        metadata,
        Column("job_id", BigInteger, nullable=False),
        Column("hook_id", Text, nullable=False),
        Column("sealed_secret", JSONB, nullable=False),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("rotated_at"),
        fkey(name, "job_id", "cron_jobs", ondelete="CASCADE"),
        fkey(name, "created_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("job_id", name=f"{name}_pkey"),
        UniqueConstraint("hook_id", name=f"{name}_hook_id_key"),
    )


def _hook_deliveries(metadata: MetaData) -> Table:
    name = "cron_hook_deliveries"
    table = Table(
        name,
        metadata,
        Column("job_id", BigInteger, nullable=False),
        Column("signature", Text, nullable=False),
        Column("delivery", Text, nullable=False),
        stamp("received_at"),
        fkey(name, "job_id", "cron_jobs", ondelete="CASCADE"),
        PrimaryKeyConstraint("job_id", "signature", name=f"{name}_pkey"),
        UniqueConstraint("job_id", "delivery", name=f"{name}_job_id_delivery_key"),
    )
    Index(f"{name}_received_idx", table.c.job_id, table.c.received_at)
    return table


def cron_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    return _jobs(metadata), _fires(metadata), _offers(metadata)


def cron_hook_tables(metadata: MetaData) -> tuple[Table, Table]:
    return _hooks(metadata), _hook_deliveries(metadata)


def cron_columns(runs: Table) -> None:
    runs.append_column(Column("cron_job_id", BigInteger))
    runs.append_constraint(
        ForeignKeyConstraint(["cron_job_id"], ["cron_jobs.id"], ondelete="SET NULL", name="runs_cron_job_id_fkey")
    )
    Index("runs_cron_job_idx", runs.c.cron_job_id, runs.c.id.desc(), postgresql_where=runs.c.cron_job_id.is_not(None))
