"""Tables of workers, their projects and pairings, machines, remote outages and project networks."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    column,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.columns import id_column, stamp, when

REMOTE_OUTAGE_KINDS = ("tls", "dns", "route", "timeout", "refused", "other")


def workers_table(metadata: MetaData) -> Table:
    workers = Table(
        "workers",
        metadata,
        id_column(),
        Column("owner_id", BigInteger, nullable=False),
        Column("token_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("hostname", Text, nullable=False),
        Column("os", Text, nullable=False),
        Column("arch", Text, nullable=False),
        Column("agent_version", Text, nullable=False),
        Column("slots", SmallInteger, nullable=False, server_default="1"),
        Column("labels", ARRAY(Text), nullable=False, server_default="{}"),
        Column("runtimes", JSONB, nullable=False, server_default="{}"),
        Column("checkouts", JSONB, nullable=False, server_default="{}"),
        Column("free_slots", SmallInteger),
        Column("allow_web_terminal", Boolean, nullable=False, server_default=false()),
        stamp("created_at"),
        when("last_heartbeat_at"),
        when("drained_at"),
        when("revoked_at"),
        Column("dispatch_from", Text, nullable=False, server_default="any"),
        Column("run_kinds", ARRAY(Text)),
        Column("features", ARRAY(Text)),
        when("steady_since"),
        Column("version_locked", Boolean, nullable=False, server_default=false()),
        Column("agent_commit", Text),
        Column("self_update", JSONB),
        when("self_update_since"),
        Column("kg_sync", JSONB),
        Column("shared", Boolean, nullable=False, server_default=false()),
        when("update_requested_at"),
        when("update_ended_at"),
        Column("update_outcome", Text),
        Column("update_reason", Text),
        Column("browser", JSONB),
        when("browser_install_requested_at"),
        when("browser_install_ended_at"),
        Column("browser_install_outcome", Text),
        Column("browser_install_reason", Text),
        when("doctor_at"),
        Column("doctor_high", SmallInteger),
        Column("doctor_medium", SmallInteger),
        Column("doctor_findings", JSONB),
        Column("health", JSONB),
        Column("machine", Text),
        Column("networks", JSONB, nullable=False, server_default="[]"),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="workers_owner_id_fkey"),
        ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT", name="workers_token_id_fkey"),
        PrimaryKeyConstraint("id", name="workers_pkey"),
        UniqueConstraint("token_id", name="workers_token_id_key"),
    )
    Index(
        "workers_name_key",
        workers.c.owner_id,
        func.lower(workers.c.name),
        unique=True,
        postgresql_where=workers.c.revoked_at.is_(None),
    )
    return workers


def nightly_table(metadata: MetaData) -> Table:
    return Table(
        "hub_nightly",
        metadata,
        Column("id", SmallInteger, nullable=False, server_default="1"),
        Column("commit_sha", Text, nullable=False),
        Column("read_at", DateTime(timezone=True), nullable=False),
        Column("version", Text),
        Column("behind_since", DateTime(timezone=True)),
        Column("behind_told_at", DateTime(timezone=True)),
        PrimaryKeyConstraint("id", name="hub_nightly_pkey"),
    )


def machine_samples_table(metadata: MetaData) -> Table:
    samples = Table(
        "machine_samples",
        metadata,
        Column("machine", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("minute", DateTime(timezone=True), nullable=False),
        Column("heartbeats", Integer, nullable=False, server_default="0"),
        Column("worker_ids", ARRAY(BigInteger), nullable=False, server_default="{}"),
        Column("cpu_pct", Float),
        Column("load1", Float),
        Column("pressure_pct", Float),
        Column("memory_used_pct", Float),
        Column("stall_pct", Float),
        Column("disk_free_gb", Float),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="machine_samples_owner_id_fkey"),
        PrimaryKeyConstraint("machine", "owner_id", "minute", name="machine_samples_pkey"),
    )
    Index("machine_samples_minute_idx", samples.c.minute)
    return samples


def worker_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table]:
    workers = workers_table(metadata)
    worker_projects = Table(
        "worker_projects",
        metadata,
        Column("worker_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="worker_projects_project_id_fkey"
        ),
        ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="CASCADE", name="worker_projects_worker_id_fkey"),
        PrimaryKeyConstraint("worker_id", "project_id", name="worker_projects_pkey"),
    )
    worker_pairings = Table(
        "worker_pairings",
        metadata,
        id_column(),
        Column("code_selector", Text, nullable=False),
        Column("code_hash", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("projects", ARRAY(BigInteger), nullable=False),
        Column("slots", SmallInteger, nullable=False, server_default="1"),
        Column("labels", ARRAY(Text), nullable=False, server_default="{}"),
        Column("allow_web_terminal", Boolean, nullable=False, server_default=false()),
        Column("attempts", SmallInteger, nullable=False, server_default="0"),
        stamp("created_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        when("used_at"),
        Column("worker_id", BigInteger),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="worker_pairings_owner_id_fkey"),
        ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="CASCADE", name="worker_pairings_worker_id_fkey"),
        PrimaryKeyConstraint("id", name="worker_pairings_pkey"),
        UniqueConstraint("worker_id", name="worker_pairings_worker_id_key"),
    )
    Index(
        "worker_pairings_selector_key",
        worker_pairings.c.code_selector,
        unique=True,
        postgresql_where=worker_pairings.c.used_at.is_(None),
    )
    Index("worker_pairings_owner_idx", worker_pairings.c.owner_id, postgresql_where=worker_pairings.c.used_at.is_(None))
    return workers, worker_projects, worker_pairings, nightly_table(metadata)


def machine_stops_table(metadata: MetaData) -> Table:
    return Table(
        "machine_stops",
        metadata,
        Column("machine", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("state", Text, nullable=False),
        Column("opened_at", DateTime(timezone=True), nullable=False),
        Column("healthy_since", DateTime(timezone=True)),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="machine_stops_owner_id_fkey"),
        PrimaryKeyConstraint("machine", "owner_id", name="machine_stops_pkey"),
    )


def remote_outages_table(metadata: MetaData) -> Table:
    outages = Table(
        "remote_outages",
        metadata,
        id_column(),
        Column("host", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("error", Text, nullable=False),
        stamp("since"),
        when("last_probe_at"),
        Column("probe_error", Text),
        when("notified_at"),
        when("ended_at"),
        PrimaryKeyConstraint("id", name="remote_outages_pkey"),
        CheckConstraint(column("kind").in_(REMOTE_OUTAGE_KINDS), name="remote_outages_kind_check"),
    )
    Index("remote_outages_open_key", outages.c.host, unique=True, postgresql_where=outages.c.ended_at.is_(None))
    Index("remote_outages_ended_at_idx", outages.c.ended_at)
    return outages


NETWORK_NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"


def project_networks_table(metadata: MetaData) -> Table:
    name = "project_networks"
    return Table(
        name,
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("targets", JSONB, nullable=False, server_default="[]"),
        Column("is_default", Boolean, nullable=False, server_default=false()),
        Column("updated_by", BigInteger),
        stamp("created_at"),
        stamp("updated_at"),
        Column("unreached_notified_at", DateTime(timezone=True)),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        PrimaryKeyConstraint("id", name=f"{name}_pkey"),
        UniqueConstraint("project_id", "name", name=f"{name}_project_id_name_key"),
        CheckConstraint(column("name").regexp_match(NETWORK_NAME_PATTERN), name=f"{name}_name_check"),
        CheckConstraint("jsonb_typeof(targets) = 'array'", name=f"{name}_targets_check"),
    )
