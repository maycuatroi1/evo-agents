"""Tables of the hub's plugin store, project plugins, configs, backends, deliveries and agent types."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Double,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from evo_agents.hub.tables.areas.canvas import CanvasTables, canvas_tables
from evo_agents.hub.tables.areas.srs import SrsTables, srs_tables
from evo_agents.hub.tables.areas.tasks import TasksTables, tasks_tables
from evo_agents.hub.tables.columns import fkey, stamp

BACKEND_STATES = ("placing", "starting", "running", "backoff")
ISOLATIONS = ("uid", "process")


def plugin_tables(metadata: MetaData, runs: Table) -> tuple[Table, Table, Table, Table, Table]:
    plugins = Table(
        "plugins",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("name", Text, nullable=False),
        Column("publisher", Text, nullable=False),
        Column("installed_version", Text),
        Column("installed_by", BigInteger),
        Column("installed_at", DateTime(timezone=True)),
        Column("disabled_reason", Text),
        Column("disabled_at", DateTime(timezone=True)),
        stamp("created_at"),
        Column("builtin", Boolean, nullable=False, server_default=false()),
        Column("project_id", BigInteger),
        Column("limited_to", ARRAY(BigInteger)),
        ForeignKeyConstraint(["installed_by"], ["users.id"], ondelete="RESTRICT", name="plugins_installed_by_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="plugins_project_id_fkey"),
        ForeignKeyConstraint(
            ["id", "installed_version"],
            ["plugin_versions.plugin_id", "plugin_versions.version"],
            ondelete="RESTRICT",
            name="plugins_installed_version_fkey",
            use_alter=True,
        ),
        PrimaryKeyConstraint("id", name="plugins_pkey"),
        UniqueConstraint("name", name="plugins_name_key"),
    )
    plugin_versions = Table(
        "plugin_versions",
        metadata,
        Column("plugin_id", BigInteger, nullable=False),
        Column("version", Text, nullable=False),
        Column("sha256", Text, nullable=False),
        Column("size", BigInteger, nullable=False),
        Column("r2_key", Text, nullable=False),
        Column("publisher", Text, nullable=False),
        Column("tier", Text, nullable=False),
        Column("manifest", JSONB, nullable=False),
        Column("signature", JSONB, nullable=False),
        Column("signature_kind", Text, nullable=False),
        Column("signed_by", Text, nullable=False),
        Column("published_by", BigInteger),
        stamp("published_at"),
        ForeignKeyConstraint(["plugin_id"], ["plugins.id"], ondelete="CASCADE", name="plugin_versions_plugin_id_fkey"),
        ForeignKeyConstraint(
            ["published_by"], ["users.id"], ondelete="RESTRICT", name="plugin_versions_published_by_fkey"
        ),
        PrimaryKeyConstraint("plugin_id", "version", name="plugin_versions_pkey"),
    )
    return plugins, plugin_versions, *_project_tables(metadata, runs)


def _project_tables(metadata: MetaData, runs: Table) -> tuple[Table, Table, Table]:
    project_plugins = Table(
        "project_plugins",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("permissions", ARRAY(Text), nullable=False, server_default="{}"),
        Column("records_level", Text),
        Column("enabled_by", BigInteger, nullable=False),
        stamp("enabled_at"),
        Column("granted_by", BigInteger, nullable=False),
        stamp("granted_at"),
        fkey("project_plugins", "project_id", "projects.id", "RESTRICT"),
        fkey("project_plugins", "plugin_id", "plugins.id", "CASCADE"),
        fkey("project_plugins", "enabled_by", "users.id", "RESTRICT"),
        fkey("project_plugins", "granted_by", "users.id", "RESTRICT"),
        PrimaryKeyConstraint("project_id", "plugin_id", name="project_plugins_pkey"),
        Index("project_plugins_plugin_idx", "plugin_id", "project_id"),
    )
    plugin_configs = Table(
        "plugin_configs",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("layer", Text, nullable=False),
        Column("project_id", BigInteger),
        Column("profile_id", BigInteger),
        Column("version", Integer, nullable=False),
        Column("values", JSONB, nullable=False, server_default="{}"),
        Column("secrets", JSONB, nullable=False, server_default="{}"),
        Column("rolled_back_to", Integer),
        Column("changed_by", BigInteger, nullable=False),
        stamp("changed_at"),
        fkey("plugin_configs", "plugin_id", "plugins.id", "CASCADE"),
        fkey("plugin_configs", "project_id", "projects.id", "RESTRICT"),
        fkey("plugin_configs", "profile_id", "agent_profiles.id", "RESTRICT"),
        fkey("plugin_configs", "changed_by", "users.id", "RESTRICT"),
        PrimaryKeyConstraint("id", name="plugin_configs_pkey"),
        UniqueConstraint(
            "plugin_id",
            "layer",
            "project_id",
            "profile_id",
            "version",
            name="plugin_configs_version_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    runs.append_column(Column("plugin_config", JSONB))
    metadata.tables["workers"].append_column(Column("plugins", ARRAY(Text), nullable=False, server_default="{}"))
    runs.append_column(Column("environment", Text))
    run_plugins = Table(
        "run_plugins",
        metadata,
        Column("run_id", BigInteger, nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("version", Text, nullable=False),
        Column("config_digest", Text, nullable=False),
        stamp("recorded_at"),
        fkey("run_plugins", "run_id", "runs.id", "CASCADE"),
        ForeignKeyConstraint(
            ["plugin_id", "version"],
            ["plugin_versions.plugin_id", "plugin_versions.version"],
            ondelete="RESTRICT",
            name="run_plugins_version_fkey",
        ),
        PrimaryKeyConstraint("run_id", "plugin_id", name="run_plugins_pkey"),
    )
    return project_plugins, plugin_configs, run_plugins


def cron_table(metadata: MetaData) -> Table:
    return Table(
        "plugin_cron",
        metadata,
        Column("id", SmallInteger, nullable=False, server_default="1"),
        Column("fired_through", DateTime(timezone=True), nullable=False),
        PrimaryKeyConstraint("id", name="plugin_cron_pkey"),
    )


def retired_table(metadata: MetaData) -> Table:
    return Table(
        "retired_project_plugins",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("permissions", ARRAY(Text), nullable=False, server_default="{}"),
        Column("enabled_by", BigInteger, nullable=False),
        Column("enabled_at", DateTime(timezone=True), nullable=False),
        Column("granted_by", BigInteger, nullable=False),
        Column("granted_at", DateTime(timezone=True), nullable=False),
        Column("settings_version", Integer),
        stamp("retired_at"),
        fkey("retired_project_plugins", "project_id", "projects.id", "RESTRICT"),
        fkey("retired_project_plugins", "plugin_id", "plugins.id", "CASCADE"),
        fkey("retired_project_plugins", "enabled_by", "users.id", "RESTRICT"),
        fkey("retired_project_plugins", "granted_by", "users.id", "RESTRICT"),
        PrimaryKeyConstraint("project_id", "plugin_id", name="retired_project_plugins_pkey"),
    )


def backend_tables(metadata: MetaData, runs: Table) -> tuple[Table, Table, Table, Table]:
    plugin_tokens = Table(
        "plugin_tokens",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("token_hash", Text, nullable=False),
        stamp("created_at"),
        Column("revoked_at", DateTime(timezone=True)),
        fkey("plugin_tokens", "plugin_id", "plugins.id", "CASCADE"),
        PrimaryKeyConstraint("id", name="plugin_tokens_pkey"),
        UniqueConstraint("token_hash", name="plugin_tokens_token_hash_key"),
        Index("plugin_tokens_plugin_idx", "plugin_id"),
    )
    plugin_backends = Table(
        "plugin_backends",
        metadata,
        Column("plugin_id", BigInteger, nullable=False),
        Column("version", Text, nullable=False),
        Column("state", Text, nullable=False),
        Column("isolation", Text, nullable=False),
        Column("pid", Integer),
        Column("restarts", Integer, nullable=False, server_default="0"),
        Column("started_at", DateTime(timezone=True)),
        Column("error", Text),
        Column("retry_at", DateTime(timezone=True)),
        stamp("reported_at"),
        fkey("plugin_backends", "plugin_id", "plugins.id", "CASCADE"),
        PrimaryKeyConstraint("plugin_id", name="plugin_backends_pkey"),
    )
    return plugin_tokens, plugin_backends, _deliveries(metadata), _agent_types(metadata, runs)


def _deliveries(metadata: MetaData) -> Table:
    deliveries = Table(
        "plugin_deliveries",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("contribution", Text, nullable=False),
        Column("payload", JSONB, nullable=False),
        Column("state", Text, nullable=False, server_default="pending"),
        Column("attempts", SmallInteger, nullable=False, server_default="0"),
        Column("put_off", SmallInteger, nullable=False, server_default="0"),
        stamp("next_at"),
        Column("last_error", Text),
        stamp("created_at"),
        Column("delivered_at", DateTime(timezone=True)),
        Column("published_at", DateTime(timezone=True)),
        fkey("plugin_deliveries", "plugin_id", "plugins.id", "CASCADE"),
        fkey("plugin_deliveries", "project_id", "projects.id", "CASCADE"),
        PrimaryKeyConstraint("id", name="plugin_deliveries_pkey"),
        Index("plugin_deliveries_plugin_idx", "plugin_id", "id"),
        Index("plugin_deliveries_created_idx", "created_at"),
    )
    Index(
        "plugin_deliveries_due_idx",
        deliveries.c.next_at,
        deliveries.c.id,
        postgresql_where=deliveries.c.state == "pending",
    )
    return deliveries


def _agent_types(metadata: MetaData, runs: Table) -> Table:
    agent_types = Table(
        "project_agent_types",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("profile_id", BigInteger, nullable=False),
        Column("run_as", BigInteger, nullable=False),
        Column("daily_usd", Double, nullable=False),
        Column("min_run_usd", Double),
        Column("enabled_by", BigInteger, nullable=False),
        stamp("enabled_at"),
        Column("disabled_at", DateTime(timezone=True)),
        fkey("project_agent_types", "project_id", "projects.id", "RESTRICT"),
        fkey("project_agent_types", "plugin_id", "plugins.id", "CASCADE"),
        fkey("project_agent_types", "profile_id", "agent_profiles.id", "RESTRICT"),
        fkey("project_agent_types", "run_as", "users.id", "RESTRICT"),
        fkey("project_agent_types", "enabled_by", "users.id", "RESTRICT"),
        PrimaryKeyConstraint("id", name="project_agent_types_pkey"),
        UniqueConstraint("project_id", "plugin_id", "name", name="project_agent_types_name_key"),
        Index("project_agent_types_plugin_idx", "plugin_id", "project_id"),
    )
    runs.append_column(Column("agent_type_id", BigInteger))
    runs.append_column(Column("pulls", JSONB))
    runs.append_constraint(fkey("runs", "agent_type_id", "project_agent_types.id", "RESTRICT"))
    typed = runs.c.agent_type_id.is_not(None)
    Index("runs_agent_type_idx", runs.c.agent_type_id, runs.c.queued_at, postgresql_where=typed)
    return agent_types


def question_table(metadata: MetaData) -> Table:
    return Table(
        "agent_questions",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("agent_type_id", BigInteger, nullable=False),
        Column("run_id", BigInteger, nullable=False),
        Column("ref", Text, nullable=False),
        Column("asker", Text, nullable=False),
        Column("cleared", JSONB, nullable=False),
        Column("outcome", Text),
        Column("answer", Text),
        Column("label", JSONB),
        stamp("created_at"),
        Column("answered_at", DateTime(timezone=True)),
        fkey("agent_questions", "plugin_id", "plugins.id", "CASCADE"),
        fkey("agent_questions", "project_id", "projects.id", "CASCADE"),
        fkey("agent_questions", "agent_type_id", "project_agent_types.id", "CASCADE"),
        fkey("agent_questions", "run_id", "runs.id", "CASCADE"),
        PrimaryKeyConstraint("id", name="agent_questions_pkey"),
        UniqueConstraint("run_id", name="agent_questions_run_id_key"),
        UniqueConstraint("plugin_id", "project_id", "ref", name="agent_questions_ref_key"),
    )


def core_plugin_tables(metadata: MetaData) -> tuple[SrsTables, TasksTables, CanvasTables, Table]:
    return srs_tables(metadata), tasks_tables(metadata), canvas_tables(metadata), question_table(metadata)
