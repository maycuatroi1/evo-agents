"""The hub's optional event bus on RabbitMQ (docs/hub.md, section Event bus).

The outbox in Postgres stays what is true; the broker only carries the news that a delivery is due."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:  # the config reads the variable here on a client install too, which has no SQLAlchemy
    from sqlalchemy.ext.asyncio import AsyncConnection

log = logging.getLogger(__name__)

BROKER_VARIABLE = "EVO_HUB_BROKER_URL"
CHANNEL = "hub_bus"
EXCHANGE = "hub.events"
NOTIFICATIONS_KEY = "notifications"
NOTIFICATIONS_QUEUE = "hub.notifications"
QUEUE_PREFIX = "hub.plugin."
QUEUE_ARGUMENTS = {"x-queue-type": "quorum", "x-single-active-consumer": True}
CHECK_TIMEOUT_SECONDS = 3.0
CHECK_EVERY_SECONDS = 15.0


class BrokerUrlError(ValueError):
    pass


def broker_url(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    raw = (env.get(BROKER_VARIABLE) or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in ("amqp", "amqps") or not parts.hostname:
        raise BrokerUrlError(f"{BROKER_VARIABLE} must be an amqp:// or amqps:// URL such as amqp://rabbitmq:5672/")
    return raw


def on() -> bool:
    return broker_url() is not None


def queue_name(plugin: str) -> str:
    return f"{QUEUE_PREFIX}{plugin}"


def routing_key(plugin: str, kind: str) -> str:
    return f"plugin.{plugin}.{kind}"


def binding(plugin: str) -> str:
    return f"plugin.{plugin}.#"


async def soon(task: str, conn: AsyncConnection) -> None:
    if not on():
        from evo_agents.hub import jobs  # procrastinate is read only when a delivery is to go out at once

        await jobs.soon(task, conn)
        return
    from sqlalchemy import func, select

    await conn.execute(select(func.pg_notify(CHANNEL, task)))


_checked: dict[str, tuple[float, str]] = {}


async def check(url: str | None = None, *, timeout: float = CHECK_TIMEOUT_SECONDS) -> str:
    url = broker_url() if url is None else url
    if url is None:
        return "off"
    kept = _checked.get(url)
    if kept is not None and time.monotonic() - kept[0] < CHECK_EVERY_SECONDS:
        return kept[1]
    import aio_pika

    try:
        connection = await asyncio.wait_for(aio_pika.connect(url, timeout=timeout), timeout)
        await connection.close()
        status = "ok"
    except Exception as exc:
        log.warning("health check: broker unavailable", extra={"error": type(exc).__name__})
        status = "error"
    _checked[url] = (time.monotonic(), status)
    return status
