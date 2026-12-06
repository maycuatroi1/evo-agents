"""The api process's one LISTEN connection (or event bus queue), shared by everything waiting for a notification."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import psycopg
from psycopg import sql

from evo_agents.hub import wake
from evo_agents.hub.db import CONNECT_TIMEOUT, KEEPALIVES

log = logging.getLogger(__name__)

APPLICATION_NAME = "evo-agents-hub-listen"
BACKOFF_SECONDS = (1.0, 60.0)

Handler = Callable[[str | None], None]


class Listener:
    def __init__(self, dsn: str, broker_url: str | None = None):
        self._dsn = dsn
        self._broker_url = broker_url
        self._handlers: dict[str, list[Handler]] = {}
        self._task: asyncio.Task | None = None
        self.up = False

    def on(self, channel: str, handler: Handler) -> None:
        if self._task is not None:
            raise RuntimeError("the listener has started; subscribe before the first claim or stream")
        self._handlers.setdefault(channel, []).append(handler)

    def start(self) -> None:
        if self._task is None or self._task.done():
            listen = self._listen() if self._broker_url is None else self._consume(self._broker_url)
            self._task = asyncio.get_running_loop().create_task(listen, name="evo-hub-listen")

    def _dispatch(self, channel: str, payload: str | None) -> None:
        for handler in self._handlers.get(channel, ()):
            try:
                handler(payload)
            except Exception:
                log.exception("a notification handler failed", extra={"channel": channel})

    async def _listen(self) -> None:
        backoff = BACKOFF_SECONDS[0]
        while True:
            try:
                conn = await psycopg.AsyncConnection.connect(
                    self._dsn,
                    autocommit=True,
                    application_name=APPLICATION_NAME,
                    connect_timeout=CONNECT_TIMEOUT,
                    **KEEPALIVES,  # a Postgres gone without a reset fails the wait for notifies, and it listens again
                )
                async with conn:
                    for channel in self._handlers:
                        await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
                    backoff, self.up = BACKOFF_SECONDS[0], True
                    for channel in self._handlers:
                        self._dispatch(channel, None)
                    async for notify in conn.notifies():
                        self._dispatch(notify.channel, notify.payload)
            except (psycopg.Error, OSError) as exc:
                self.up = False
                log.warning(
                    "cannot listen for notifications; claims and run streams look every few seconds instead",
                    extra={"error": type(exc).__name__, "retry_s": backoff},
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_SECONDS[1])

    async def _consume(self, url: str) -> None:
        import aio_pika

        backoff = BACKOFF_SECONDS[0]
        while True:
            try:
                connection = await aio_pika.connect(url, timeout=wake.CONNECT_TIMEOUT)
                async with connection:
                    channel = await connection.channel()
                    exchange = await channel.declare_exchange(wake.EXCHANGE, aio_pika.ExchangeType.DIRECT, durable=True)
                    queue = await channel.declare_queue(exclusive=True, auto_delete=True)
                    for name in self._handlers:
                        await queue.bind(exchange, routing_key=name)
                    backoff, self.up = BACKOFF_SECONDS[0], True
                    for name in self._handlers:
                        self._dispatch(name, None)
                    async with queue.iterator(no_ack=True) as messages:
                        async for message in messages:
                            self._dispatch(message.routing_key or "", message.body.decode())
                error = "closed"
            except Exception as exc:
                error = type(exc).__name__
            self.up = False
            log.warning(
                "cannot take wake-ups from the broker; claims and run streams look every few seconds instead",
                extra={"error": error, "retry_s": backoff},
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_SECONDS[1])

    async def close(self) -> None:
        self.up = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
