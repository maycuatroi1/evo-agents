"""Alembic environment of the hub schema, run only through ``evo_agents.hub.migrate``."""

from alembic import context

from evo_agents.hub.migrate import limit_revision
from evo_agents.hub.migrations.owned import PLUGIN_OWNED_TABLES
from evo_agents.hub.plugin.schema import installed_tables
from evo_agents.hub.tables.core import metadata

config = context.config
connection = config.attributes.get("connection")
if connection is None or context.is_offline_mode():
    raise RuntimeError("hub migrations run through `evo-agents hub migrate`, not the alembic command")

applied = config.attributes.get("applied")
limit_revision(connection)


def record(ctx, step, heads, run_args) -> None:
    limit_revision(connection)
    if applied is not None and step.up_revision_id:
        applied.append(step.up_revision_id)


target_metadata = metadata


PLUGIN_TABLES = PLUGIN_OWNED_TABLES | installed_tables()


def _plugins(name: str | None) -> bool:
    return name is not None and (name in PLUGIN_TABLES or name.startswith("alembic_version_"))


def include_name(name, type_, parent_names) -> bool:
    if type_ == "table":
        return not (name.startswith("procrastinate_") or _plugins(name))
    return not _plugins(parent_names.get("table_name"))


def include_object(item, name, type_, reflected, compare_to) -> bool:
    if type_ == "table":
        return not _plugins(name)
    table = getattr(item, "table", None)
    return table is None or not _plugins(table.name)


context.configure(
    connection=connection,
    target_metadata=target_metadata,
    include_name=include_name,
    include_object=include_object,
    compare_type=True,
    compare_server_default=True,
    on_version_apply=record,
    # one transaction over the whole chain would take thousands of locks
    transaction_per_migration=bool(config.attributes.get("transaction_per_migration")),
)
with context.begin_transaction():
    context.run_migrations()
