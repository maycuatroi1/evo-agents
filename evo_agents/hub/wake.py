"""Wake-ups between the hub processes: Postgres NOTIFY, or the event bus once the transaction commits."""

from __future__ import annotations

import asyncio
import logging
import weakref
from typing import TYPE_CHECKING

from evo_agents.hub import bus
from evo_agents.infra.retry import Exponential, RetryPolicy

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection
    from sqlalchemy.ext.asyncio import AsyncConnection

log = logging.getLogger(__name__)

EXCHANGE = "hub.wake"
CONNECT_TIMEOUT = 5.0
BACKOFF = (1.0, 60.0)
RECONNECT = RetryPolicy(Exponential(*BACKOFF), tries=None)
_KEPT = "hub_wake_kept"
_DUE = "hub_wake_due"


async def notify(conn: AsyncConnection, channel: str, payload: str) -> None:
    if not bus.on():
        await conn.execute(_pg_notify(channel, payload))
        return
    sync = conn.sync_connection
    assert sync is not None
    _keep(sync, channel, payload)


def notify_sync(connection: Connection, channel: str, payload: str) -> None:
    if not bus.on():
        connection.execute(_pg_notify(channel, payload))
        return
    _keep(connection, channel, payload)


def _pg_notify(channel: str, payload: str):
    from sqlalchemy import func, select

    return select(func.pg_notify(channel, payload))


def _keep(connection: Connection, channel: str, payload: str) -> None:
    _watch(connection.engine)
    if not connection.in_transaction():
        _publish({(channel, payload)})
        return
    connection.info.setdefault(_KEPT, set()).add((channel, payload))


def _watch(engine) -> None:
    from sqlalchemy import event

    if event.contains(engine, "commit", _committed):
        return
    event.listen(engine, "commit", _committed)
    event.listen(engine, "rollback", _rolled_back)
    event.listen(engine, "begin", _began)
    event.listen(engine.pool, "checkin", _checked_in)  # kept by dispose(), which recreates the pool


def _committed(connection) -> None:
    kept = connection.info.pop(_KEPT, None)
    if kept:
        connection.info.setdefault(_DUE, set()).update(kept)


def _rolled_back(connection) -> None:
    # .info of an invalidated connection raises PendingRollbackError, hiding the error being rolled back.
    if connection.invalidated:
        return
    connection.info.pop(_KEPT, None)


def _began(connection) -> None:
    due = connection.info.pop(_DUE, None)
    if due:
        _publish(due)


def _checked_in(dbapi_connection, record) -> None:
    if record is None:
        return
    record.info.pop(_KEPT, None)
    due = record.info.pop(_DUE, None)
    if due:
        _publish(due)


_publishers: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _Publisher] = weakref.WeakKeyDictionary()


def _publish(wakes: set[tuple[str, str]]) -> None:
    url = bus.broker_url()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.warning("a wake-up outside an event loop is dropped", extra={"wakes": len(wakes)})
        return
    if url is None:
        return
    publisher = _publishers.get(loop)
    if publisher is None or publisher.url != url:
        publisher = _publishers[loop] = _Publisher(url)
    publisher.send(wakes)


class _Publisher:
    def __init__(self, url: str):
        self.url = url
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._connection = None

    def send(self, wakes: set[tuple[str, str]]) -> None:
        for wake in sorted(wakes):
            self._queue.put_nowait(wake)
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="evo-hub-wake-publish")

    async def _run(self) -> None:
        import aio_pika

        failures = 0
        while True:
            channel, payload = await self._queue.get()
            try:
                if self._connection is None or self._connection.is_closed:
                    self._connection = await aio_pika.connect(self.url, timeout=CONNECT_TIMEOUT)
                    self._exchange = await (await self._connection.channel()).declare_exchange(
                        EXCHANGE, aio_pika.ExchangeType.DIRECT, durable=True
                    )
                await self._exchange.publish(aio_pika.Message(payload.encode()), routing_key=channel)
                failures = 0
            except Exception as exc:  # the broker away: the waiting look again on their own
                wait = RECONNECT.delay(failures)
                failures += 1
                dropped = 1 + self._queue.qsize()
                while not self._queue.empty():
                    self._queue.get_nowait()
                log.warning(
                    "cannot publish wake-ups; who waits looks again on their own",
                    extra={"error": type(exc).__name__, "dropped": dropped, "retry_s": wait},
                )
                await self._drop_connection()
                await asyncio.sleep(wait)

    async def _drop_connection(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                await connection.close()
            except Exception:
                pass

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._drop_connection()


async def close() -> None:
    publisher = _publishers.pop(asyncio.get_running_loop(), None)
    if publisher is not None:
        await publisher.close()
