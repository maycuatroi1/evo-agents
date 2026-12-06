"""The hub's Postgres access: one psycopg 3 ``AsyncConnectionPool`` per process, and a SQLAlchemy engine on it."""

from __future__ import annotations

import asyncio
import logging
import sys
import sysconfig
from contextlib import suppress
from contextvars import ContextVar
from time import monotonic

import psycopg
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from sqlalchemy import ColumnElement, any_, bindparam, column, event, func, literal, select, table
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql.psycopg import _log_notices
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from evo_agents.hub.api import route
from evo_agents.hub.config.core import HubConfig

log = logging.getLogger(__name__)

APPLICATION_NAME = "evo-agents-hub"
CONNECT_TIMEOUT = 10
CHECK_TIMEOUT = 5.0
# Without keepalives a connection to a server that is gone waits forever; these fail it within about 25 s.
KEEPALIVES = {"keepalives": 1, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 3}
CONNECT_KWARGS = {
    "application_name": APPLICATION_NAME,
    "connect_timeout": CONNECT_TIMEOUT,
    "tcp_user_timeout": 30_000,
    **KEEPALIVES,
}
HOLD_LOG_SECONDS = 1.0
HOLDERS_LOGGED = 30

holder: ContextVar[str] = ContextVar("evo_hub_pool_holder", default="-")


_LIBRARY = tuple({sysconfig.get_paths()[key] for key in ("stdlib", "platstdlib", "purelib", "platlib")} | {__file__})

_WRAPPERS = frozenset({"__aenter__", "__aexit__"})


def _call_site() -> str:
    frame = sys._getframe(1)
    while frame is not None:
        path = frame.f_code.co_filename
        ours = "evo_agents/" in path and path != __file__
        wrapper = frame.f_code.co_name in _WRAPPERS
        if not wrapper and (ours or not (path.startswith(_LIBRARY) or path.startswith("<"))):
            short = path[path.rfind("evo_agents/") :] if ours else path.rsplit("/", 1)[-1]
            return f"{short}:{frame.f_lineno} in {frame.f_code.co_name}"
        frame = frame.f_back
    return "-"


def _holder() -> str:
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    name = task.get_name() if task is not None else ""
    return holder.get() if not name or name.startswith("Task-") else f"{holder.get()} task:{name}"


class PooledConnection(psycopg.AsyncConnection):
    async def close(self) -> None:
        pool = getattr(self, "_pool", None)
        if self.closed and pool is not None and getattr(pool, "close_returns", False):
            await pool.putconn(self)
            return
        await super().close()


class TimedPool(AsyncConnectionPool):
    def __init__(self, *args, **kwargs):
        self._out: dict[int, tuple[float, str]] = {}
        self._sites: dict[int, str] = {}
        super().__init__(*args, **kwargs)

    async def getconn(self, timeout: float | None = None):
        who, asked = _holder(), monotonic()
        try:
            conn = await super().getconn(timeout)
        except PoolTimeout:
            log.warning(
                "pool timeout",
                extra={"holder": who, "waited_ms": _ms(monotonic() - asked), "out": self.holders()},
            )
            raise
        self._out[id(conn)] = (monotonic(), who)
        self._sites[id(conn)] = _call_site()
        return conn

    async def putconn(self, conn) -> None:
        taken, site = self._out.pop(id(conn), None), self._sites.pop(id(conn), "-")
        if taken is not None and (held := monotonic() - taken[0]) >= HOLD_LOG_SECONDS:
            log.info("pool connection held long", extra={"holder": taken[1], "call_site": site, "held_ms": _ms(held)})
        await super().putconn(conn)

    def serving(self, within: float, but: str = "") -> bool:
        since = monotonic() - within
        return any(taken >= since and not (but and but in who) for taken, who in list(self._out.values()))

    def holders(self) -> list[dict]:
        now = monotonic()
        out = sorted(self._out.values())[:HOLDERS_LOGGED]
        return [{"holder": who, "held_ms": _ms(now - taken)} for taken, who in out]


async def check_connection(conn) -> None:
    await asyncio.wait_for(AsyncConnectionPool.check_connection(conn), CHECK_TIMEOUT)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def create_pool(config: HubConfig, *, heartbeat: bool = False) -> AsyncConnectionPool:
    size = (1, config.heartbeat_pool_size) if heartbeat else (config.pool_min_size, config.pool_max_size)
    pool = TimedPool(
        config.dsn,
        connection_class=PooledConnection,
        min_size=size[0],
        max_size=size[1],
        timeout=config.pool_timeout,
        kwargs=CONNECT_KWARGS,
        check=check_connection,
        name="evo-hub-heartbeat" if heartbeat else "evo-hub",
        close_returns=True,  # a connection the engine closes goes back to the pool
        open=False,
    )
    if heartbeat:
        live.append(pool)
    else:
        live[:] = [pool]
    return pool


live: list[TimedPool] = []

HEARTBEAT_PATHS = frozenset({route("worker/heartbeat"), route("worker/claim")})


def engine_for(state, path: str) -> AsyncEngine:
    if path in HEARTBEAT_PATHS:
        engine = getattr(state, "heartbeat_engine", None)
        if engine is not None:
            return engine
    return state.engine


async def open_pool(config: HubConfig, *, heartbeat: bool = False) -> AsyncConnectionPool:
    pool = create_pool(config, heartbeat=heartbeat)
    try:
        await pool.open(wait=True, timeout=config.pool_timeout)
    except BaseException:
        await pool.close()
        raise
    return pool


def make_engine(pool: AsyncConnectionPool) -> AsyncEngine:
    engine = create_async_engine("postgresql+psycopg://", poolclass=NullPool, async_creator=pool.getconn)
    event.listen(engine.sync_engine.pool, "close", _undo_connect_hook)
    return engine


def _undo_connect_hook(dbapi_connection, connection_record) -> None:
    with suppress(ValueError):
        dbapi_connection.driver_connection.remove_notice_handler(_log_notices)


def one_of(target: ColumnElement, values=None, *, name: str | None = None) -> ColumnElement[bool]:
    array = ARRAY(target.type)
    bound = bindparam(name, type_=array) if name is not None else literal(list(values), array)
    return target == any_(bound)


async def driver(conn: AsyncConnection) -> psycopg.AsyncConnection:
    return (await conn.get_raw_connection()).driver_connection


async def schema_revision(engine: AsyncEngine, timeout: float) -> str | None:
    version = table("alembic_version", column("version_num")).c.version_num  # Alembic's table, not in tables.py

    async def query() -> str | None:
        async with engine.begin() as conn:
            await conn.execute(select(func.set_config("statement_timeout", f"{int(timeout * 1000)}ms", True)))
            revisions = (await conn.execute(select(version).order_by(version))).scalars().all()
        return ",".join(revisions) or None

    return await asyncio.wait_for(query(), timeout=timeout + 1)
