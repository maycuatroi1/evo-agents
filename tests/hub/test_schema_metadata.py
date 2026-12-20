import functools
import gc
import warnings

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import psycopg
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from evo_agents.hub.migrate import alembic_config, migrate
from evo_agents.hub.migrations.owned import PLUGIN_OWNED_TABLES
from evo_agents.hub.plugin.schema import installed_tables
from evo_agents.hub.tables import core as tables
from tests.hub.test_migrate import TABLES

GENERATED_COLUMN_WARNING = "memories.search"


def engine_on(db):
    return create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(db.dsn), poolclass=NullPool)


@functools.cache
def plugin_tables() -> frozenset[str]:
    return PLUGIN_OWNED_TABLES | installed_tables()


def _plugins(name: str | None) -> bool:
    return name is not None and (name in plugin_tables() or name.startswith("alembic_version_"))


def include_name(name, type_, parent_names) -> bool:
    if type_ == "table":
        return not (name.startswith("procrastinate_") or _plugins(name))
    return not _plugins(parent_names.get("table_name"))


def include_object(item, name, type_, reflected, compare_to) -> bool:
    table = name if type_ == "table" else getattr(getattr(item, "table", None), "name", None)
    return not _plugins(table)


def hub_tables() -> set[str]:
    return set(tables.metadata.tables) - PLUGIN_OWNED_TABLES


def test_the_metadata_holds_the_two_hundred_and_sixty_eight_hub_tables():
    assert hub_tables() == TABLES - pg.QUEUE_TABLES - PLUGIN_OWNED_TABLES
    assert len(hub_tables()) == 268
    assert len(PLUGIN_OWNED_TABLES) == 14 and PLUGIN_OWNED_TABLES <= TABLES


def test_the_metadata_matches_the_schema_at_head(hub_db):
    migrate(hub_db.dsn)
    engine = engine_on(hub_db)
    gc.collect()
    try:
        with engine.connect() as conn, warnings.catch_warnings(record=True) as warned:
            warnings.simplefilter("always")
            context = MigrationContext.configure(
                conn,
                opts={
                    "compare_type": True,
                    "compare_server_default": True,
                    "include_name": include_name,
                    "include_object": include_object,
                },
            )
            diff = compare_metadata(context, tables.metadata)
    finally:
        engine.dispose()
    assert diff == []
    assert [str(w.message) for w in warned if GENERATED_COLUMN_WARNING not in str(w.message)] == []


@pytest.mark.filterwarnings(f"ignore:Computed default on {GENERATED_COLUMN_WARNING}")
def test_autogenerate_reads_the_metadata_and_finds_nothing_to_do(hub_db):
    migrate(hub_db.dsn)
    config = alembic_config()
    engine = engine_on(hub_db)
    try:
        with engine.connect() as conn:
            config.attributes["connection"] = conn
            command.check(config)
    finally:
        engine.dispose()
