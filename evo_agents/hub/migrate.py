"""Alembic migrations of the hub database and of each core plugin's tables, applied under a Postgres advisory lock.
A database at a revision this package does not know is refused before anything runs."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import BigInteger, column, create_engine, func, literal, select, table
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

from evo_agents import __version__
from evo_agents.hub.plugin import schema as plugin_schema
from evo_agents.hub.plugin.schema import PluginChain, PluginSchemaError

log = logging.getLogger(__name__)

LOCK_KEY = 0x65766F2D687562
LOCK_TIMEOUT_SECONDS = 300.0
LOCK_POLL_SECONDS = 0.2
CONNECT_TIMEOUT = 10
# A revision blocked behind a running query fails and rolls back instead of holding up the hub's start.
REVISION_TIMEOUTS = {"lock_timeout": 30.0, "statement_timeout": 1200.0}
APPLICATION_NAME = "evo-agents-hub-migrate"


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class PluginMigration:
    plugin_id: str
    before: tuple[str, ...]
    after: tuple[str, ...]
    applied: tuple[str, ...]
    error: str | None = None


@dataclass(frozen=True)
class MigrationResult:
    before: tuple[str, ...]
    after: tuple[str, ...]
    applied: tuple[str, ...]
    plugins: tuple[PluginMigration, ...] = ()


def script_location() -> Path:
    return Path(str(resources.files("evo_agents.hub") / "migrations"))


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(script_location()).replace("%", "%%"))
    return config


def head_revision() -> str:
    heads = ScriptDirectory.from_config(alembic_config()).get_heads()
    if len(heads) != 1:
        raise MigrationError(f"the hub migrations must form one chain, found heads {sorted(heads)}")
    return heads[0]


def revisions() -> tuple[str, ...]:
    script = ScriptDirectory.from_config(alembic_config())
    return tuple(reversed([revision.revision for revision in script.walk_revisions(head=head_revision())]))


def _engine(dsn: str):
    def connect():
        return psycopg.connect(dsn, connect_timeout=CONNECT_TIMEOUT, application_name=APPLICATION_NAME)

    return create_engine("postgresql+psycopg://", creator=connect, poolclass=NullPool)


ALEMBIC_VERSION = table("alembic_version", column("version_num"))


def plugin_script_location() -> Path:
    return Path(str(resources.files("evo_agents.hub") / "plugin_migrations"))


def plugin_alembic_config(chain: PluginChain, metadata) -> Config:
    config = Config()
    config.set_main_option("script_location", str(plugin_script_location()).replace("%", "%%"))
    config.set_main_option("path_separator", "os")
    config.set_main_option("version_locations", str(plugin_schema.versions_directory(chain)).replace("%", "%%"))
    config.attributes["chain"] = chain
    config.attributes["metadata"] = metadata
    return config


def plugin_script(chain: PluginChain, config: Config) -> tuple[ScriptDirectory, str]:
    script = ScriptDirectory.from_config(config)
    try:
        heads = script.get_heads()
        known = [revision.revision for revision in script.walk_revisions()]
    except Exception as exc:
        raise PluginSchemaError(f"{chain.plugin_id}: its revisions do not read: {type(exc).__name__}: {exc}") from None
    if len(heads) != 1:
        raise PluginSchemaError(f"{chain.plugin_id}: its migrations must form one chain, found heads {sorted(heads)}")
    wrong = sorted(name for name in known if not name.startswith(chain.revision_prefix))
    if wrong:
        raise PluginSchemaError(
            f"{chain.plugin_id}: revisions {', '.join(wrong)} must start with {chain.revision_prefix}"
        )
    return script, heads[0]


def limit_revision(conn: Connection) -> None:
    outside = not conn.in_transaction()
    for name, seconds in REVISION_TIMEOUTS.items():
        conn.execute(select(func.set_config(name, f"{int(seconds * 1000)}ms", False)))
    if outside:
        conn.commit()


def _key():
    return literal(LOCK_KEY, BigInteger)


def _lock(conn: Connection, timeout: float) -> None:
    if _try_lock(conn):
        return
    log.info("waiting for the migration lock held by another hub process", extra={"timeout_s": timeout})
    started = time.monotonic()
    while not _try_lock(conn):
        if time.monotonic() - started >= timeout:
            raise MigrationError(f"another process held the migration lock for more than {timeout:.0f}s")
        time.sleep(LOCK_POLL_SECONDS)
    log.info("migration lock acquired", extra={"waited_s": round(time.monotonic() - started, 3)})


def _try_lock(conn: Connection) -> bool:
    taken = bool(conn.execute(select(func.pg_try_advisory_lock(_key()))).scalar())
    conn.commit()  # the lock, taken for the session, stays
    return taken


def _recorded(conn: Connection, name: str = "alembic_version") -> tuple[str, ...]:
    if conn.execute(select(func.to_regclass(name))).scalar() is None:
        return ()
    version = (
        ALEMBIC_VERSION.c.version_num if name == "alembic_version" else table(name, column("version_num")).c.version_num
    )
    return tuple(conn.execute(select(version).order_by(version)).scalars())


def _plugin_chain(conn: Connection, chain: PluginChain) -> PluginMigration:
    metadata = plugin_schema.load_metadata(chain)
    config = plugin_alembic_config(chain, metadata)
    script, head = plugin_script(chain, config)
    known = {revision.revision for revision in script.walk_revisions()}
    with conn.begin():
        before = _recorded(conn, chain.version_table)
        unknown = sorted(set(before) - known)
        if unknown:
            raise PluginSchemaError(
                f"{chain.plugin_id}: the database is at revision {', '.join(unknown)}, which the installed release of "
                f"the plugin does not know (its newest is {head})"
            )
        applied: list[str] = []
        config.attributes["connection"] = conn
        config.attributes["applied"] = applied
        command.upgrade(config, "head")
        after = _recorded(conn, chain.version_table)
    return PluginMigration(chain.plugin_id, before, after, tuple(applied))


def _plugin_chains(conn: Connection, chains: list[PluginChain], *, strict: bool) -> tuple[PluginMigration, ...]:
    done = []
    for chain in chains:
        try:
            done.append(_plugin_chain(conn, chain))
        except Exception as exc:
            if strict:
                raise MigrationError(f"core plugin {chain.plugin_id}: {type(exc).__name__}: {exc}") from exc
            log.warning(
                "core plugin migrations not applied",
                extra={"plugin": chain.plugin_id, "error": f"{type(exc).__name__}: {exc}"},
            )
            done.append(PluginMigration(chain.plugin_id, (), (), (), f"{type(exc).__name__}: {exc}"))
            continue
        if done[-1].applied:
            log.info(
                "core plugin migrations applied", extra={"plugin": chain.plugin_id, "applied": list(done[-1].applied)}
            )
    return tuple(done)


def _unlock(conn: Connection) -> None:
    try:
        conn.execute(select(func.pg_advisory_unlock(_key())))
        conn.commit()
    except Exception as exc:
        log.warning("could not release the migration lock: %s", type(exc).__name__)


@contextmanager
def _chain_transaction(conn: Connection) -> Iterator[None]:
    conn.begin()
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def migrate(
    dsn: str, *, lock_timeout: float = LOCK_TIMEOUT_SECONDS, plugins=None, only: str | None = None
) -> MigrationResult:
    chains = plugin_schema.chains(plugins)
    if only is not None:
        chains = [chain for chain in chains if chain.plugin_id == only]
        if not chains:
            raise MigrationError(f"no installed core plugin {only} carries tables of its own")
    config = alembic_config()
    script = ScriptDirectory.from_config(config)
    head = head_revision()
    known = {revision.revision for revision in script.walk_revisions()}
    engine = _engine(dsn)
    try:
        with engine.connect() as conn:
            _lock(conn, lock_timeout)
            try:
                with _chain_transaction(conn):
                    before = _recorded(conn)
                    unknown = sorted(set(before) - known)
                    if unknown:
                        raise MigrationError(
                            f"the database is at revision {', '.join(unknown)}, which evo-agents {__version__} does "
                            f"not know (its newest is {head}): run the release that wrote it, or a later one"
                        )
                    applied: list[str] = []
                    config.attributes["connection"] = conn
                    config.attributes["applied"] = applied
                    if only is None:
                        command.upgrade(config, "head")
                    elif set(before) != {head}:
                        raise MigrationError(f"the hub's schema is not at {head}: run evo-agents hub migrate first")
                    after = _recorded(conn)
                done = _plugin_chains(conn, chains, strict=only is not None)
            finally:
                _unlock(conn)
    finally:
        engine.dispose()
    result = MigrationResult(before, after, tuple(applied), done)
    if result.applied:
        log.info("migrations applied", extra={"applied": list(result.applied), "schema": head})
    else:
        log.info("schema already at head", extra={"schema": head})
    return result


@dataclass(frozen=True)
class ChainStatus:
    chain: str
    version_table: str
    recorded: tuple[str, ...]
    head: str | None
    error: str | None = None


def status(dsn: str, plugins=None) -> list[ChainStatus]:
    engine = _engine(dsn)
    found = []
    try:
        with engine.connect() as conn:
            found.append(ChainStatus("hub", "alembic_version", _recorded(conn), head_revision()))
            for chain in plugin_schema.chains(plugins):
                recorded = _recorded(conn, chain.version_table)
                try:
                    config = plugin_alembic_config(chain, plugin_schema.load_metadata(chain))
                    head = plugin_script(chain, config)[1]
                except PluginSchemaError as exc:
                    found.append(ChainStatus(chain.plugin_id, chain.version_table, recorded, None, str(exc)))
                    continue
                found.append(ChainStatus(chain.plugin_id, chain.version_table, recorded, head))
    finally:
        engine.dispose()
    return found
