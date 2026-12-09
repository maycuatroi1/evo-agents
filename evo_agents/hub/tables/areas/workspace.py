"""Tables of a project's workspace for first-party apps: member tasks, webhooks, DLP policies and gateway calls."""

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
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import stamp


def member_task_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    tasks = Table(
        "member_tasks",
        metadata,
        Column("task_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("input", JSONB, nullable=False, server_default="{}"),
        Column("assets", JSONB, nullable=False, server_default="[]"),
        stamp("created_at"),
        PrimaryKeyConstraint("task_id", name="member_tasks_pkey"),
        ForeignKeyConstraint(["task_id"], ["runs.id"], ondelete="CASCADE", name="member_tasks_task_id_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="member_tasks_project_id_fkey"),
        Index("member_tasks_project_id_idx", "project_id"),
    )
    hooks = Table(
        "project_webhooks",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("url", Text, nullable=False),
        Column("events", ARRAY(Text), nullable=False),
        Column("sealed_secret", JSONB, nullable=False),
        Column("active", Boolean, nullable=False, server_default="true"),
        Column("created_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        PrimaryKeyConstraint("id", name="project_webhooks_pkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="project_webhooks_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="SET NULL", name="project_webhooks_created_by_fkey"
        ),
        Index("project_webhooks_project_id_idx", "project_id"),
    )
    deliveries = Table(
        "webhook_deliveries",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("webhook_id", BigInteger, nullable=False),
        Column("event", Text, nullable=False),
        Column("payload", JSONB, nullable=False),
        Column("state", Text, nullable=False, server_default="pending"),
        Column("attempts", Integer, nullable=False, server_default="0"),
        Column("next_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("last_status", Integer),
        Column("last_error", Text),
        stamp("created_at"),
        Column("delivered_at", DateTime(timezone=True)),
        PrimaryKeyConstraint("id", name="webhook_deliveries_pkey"),
        ForeignKeyConstraint(
            ["webhook_id"], ["project_webhooks.id"], ondelete="CASCADE", name="webhook_deliveries_webhook_id_fkey"
        ),
        Index("webhook_deliveries_due_idx", "state", "next_at"),
        Index("webhook_deliveries_webhook_id_idx", "webhook_id"),
    )
    return tasks, hooks, deliveries


def dlp_tables(metadata: MetaData) -> tuple[Table, Table]:
    policies = Table(
        "dlp_policies",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("mode", Text, nullable=False),
        Column("kinds", ARRAY(Text), nullable=False),
        Column("keywords", ARRAY(Text), nullable=False, server_default="{}"),
        Column("updated_by", BigInteger),
        stamp("updated_at"),
        PrimaryKeyConstraint("project_id", name="dlp_policies_pkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="dlp_policies_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name="dlp_policies_updated_by_fkey"),
    )
    counts = Table(
        "dlp_counts",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("surface", Text, nullable=False),
        Column("action", Text, nullable=False),
        Column("count", BigInteger, nullable=False, server_default="0"),
        stamp("last_at"),
        PrimaryKeyConstraint("project_id", "kind", "surface", "action", name="dlp_counts_pkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="dlp_counts_project_id_fkey"),
    )
    return policies, counts


def gateway_calls_table(metadata: MetaData) -> Table:
    return Table(
        "gateway_calls",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("run_id", BigInteger),
        Column("user_id", BigInteger),
        Column("surface", Text, nullable=False),
        Column("model", Text),
        Column("sink", Text),
        Column("action", Text, nullable=False),
        Column("findings", JSONB, nullable=False, server_default="{}"),
        stamp("at"),
        PrimaryKeyConstraint("id", name="gateway_calls_pkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="gateway_calls_project_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="gateway_calls_run_id_fkey"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL", name="gateway_calls_user_id_fkey"),
        Index("gateway_calls_project_id_idx", "project_id", "id"),
    )
