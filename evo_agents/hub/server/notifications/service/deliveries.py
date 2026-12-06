"""The job hub.deliver_notifications, which sends the outbox out."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import bus, jobs
from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.notifications.models import (
    BACKOFF_MAX_SECONDS,
    BACKOFF_SECONDS,
    DECISION_CLOSED,
    DELIVERY_BATCH,
    EDIT_BATCH,
    ITEM_CLOSED,
    NO_GRANT,
    OUTGOING,
    SEND_TIMEOUT_SECONDS,
    SESSION_ENDED,
    WEB,
    WITHHELD,
    ChannelGone,
    Outgoing,
    RetryAfter,
    Sending,
    Undeliverable,
)
from evo_agents.hub.server.notifications.repository import outbox
from evo_agents.hub.server.notifications.service import coalesce
from evo_agents.hub.server.notifications.service.channels import (
    PASS_BLOBS,
    SENDING,
    Channel,
    error_text,
    loaded_class,
)
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER as NOTIFIER
from evo_agents.hub.server.push import repository as push_repository
from evo_agents.hub.server.push.models import SIGN_IN_ENDED
from evo_agents.hub.server.push.service import tiers
from evo_agents.hub.tables.areas.push import PUSH

log = logging.getLogger(__name__)


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_SECONDS * 2 ** max(0, attempts - 1), BACKOFF_MAX_SECONDS))


def _target(row) -> tuple[str, dict]:
    if row.device_id is not None:
        return row.device_kind, {**(row.device_params or {}), "address": row.device_address}
    if row.has_channel:
        return row.channel_kind, dict(row.channel_config or {})
    return WEB, {}


def _refused(row, cls: type[Channel] | None, missing: str) -> str | None:
    if cls is None:
        return missing
    if row.has_channel and not row.enabled:
        return "the channel was turned off before the notification went out"
    if (row.has_channel or row.device_id is not None) and not row.granted:
        return NO_GRANT
    if row.has_channel and (cls.needs_session or row.token_id is not None) and not row.session_live:
        return SESSION_ENDED
    if row.device_id is not None and not row.device_live:
        return SIGN_IN_ENDED
    return None


async def _gone(conn: AsyncConnection, row, reason: str) -> None:
    if row.device_id is not None:
        removed = await push_repository.remove_device(conn, row.device_id)
        if removed is not None:
            await audit.record(
                conn,
                actor_id=None,
                token_id=None,
                action=audit.PUSH_DEVICE_REMOVE,
                target=f"push_device:{removed[0]} kind={removed[1]} user={removed[2]} by=hub",
            )
    elif row.channel_id is not None:
        await outbox.turn_off(conn, row.channel_id, reason)


async def _instance(conn: AsyncConnection, delivery_id: int, kind: str, cls, instances: dict, config):
    channel = instances.get(kind)
    if channel is None:
        try:
            channel = instances[kind] = cls(config)
        except Exception as exc:
            await outbox.failed(conn, delivery_id, f"the class of channels of kind {kind} failed: {error_text(exc)}")
            log.warning("notification channel not made", extra={"delivery_id": delivery_id, "channel": kind})
    return channel


async def _not_sent(conn: AsyncConnection, delivery_id: int, row, kind: str, exc: Exception) -> str:
    where = {"delivery_id": delivery_id, "channel": kind}
    windowed = _windowed(row)
    if windowed and row.past_window:
        await outbox.failed(conn, delivery_id, error_text(exc) or "the channel failed")
        log.warning("notification delivery of a decision failed past its window", extra=where)
        return "failed"
    if isinstance(exc, RetryAfter):
        await outbox.later(conn, delivery_id, timedelta(seconds=exc.seconds), error_text(exc), windowed)
        log.info("notification delivery waits as its channel asked", extra=where)
        return "retried"
    error = error_text(exc) or "the channel failed"
    if isinstance(exc, Undeliverable):
        await outbox.failed(conn, delivery_id, error)
        if isinstance(exc, ChannelGone):
            await _gone(conn, row, str(exc) or error)
        log.warning("notification undeliverable", extra=where)
        return "failed"
    if row.attempts + 1 >= runs.MAX_DELIVERY_ATTEMPTS:
        await outbox.failed(conn, delivery_id, error)
        log.warning("notification delivery failed", extra=where)
        return "failed"
    await outbox.retry(conn, delivery_id, backoff(row.attempts + 1), error, windowed)
    log.info("notification delivery to try again", extra=where)
    return "retried"


def _windowed(row) -> bool:
    return bool(row.has_channel) and row.decision_id is not None


def _withheld(row, notification: Outgoing) -> str | None:
    extra = notification.extra or {}
    if not row.has_channel or extra.get("restricted") is not True:
        return None
    said = extra.get("restricted_by")
    return said if said in WITHHELD else None


async def _deliver_one(conn: AsyncConnection, delivery_id: int, instances: dict, config) -> str | None:
    row = await outbox.lock_due(conn, delivery_id)
    if row is None:
        return None
    found = row._mapping
    notification = Outgoing(**{name: found[name] for name in OUTGOING})
    kind, target = _target(row)
    cls, missing = loaded_class(kind)
    refused = _refused(row, cls, missing)
    if refused is None and row.device_id is not None and await tiers.closed(conn, row.decision_id):
        refused = DECISION_CLOSED
    if refused is None and row.has_channel and row.edit_of is None and row.item_closed:
        refused = ITEM_CLOSED
    if refused is not None:
        await outbox.failed(conn, delivery_id, refused)
        if refused in (SESSION_ENDED, SIGN_IN_ENDED):
            await _gone(conn, row, refused)
        log.info("notification not delivered", extra={"delivery_id": delivery_id, "channel": kind, "why": refused})
        return "failed"
    if row.device_id is not None or (row.has_channel and row.edit_of is None):
        quiet = PUSH if row.device_id is not None else row.channel_kind
        held = await tiers.held_until(conn, user_id=row.user_id, config=config, channel=quiet)
        if held is not None:
            await outbox.held(conn, delivery_id, held)
            where = {"delivery_id": delivery_id, "channel": quiet, "until": held.isoformat()}
            log.info("notification held for quiet hours", extra=where)
            return None
    notification = await coalesce.gathered(conn, delivery_id, row, notification)
    channel = await _instance(conn, delivery_id, kind, cls, instances, config)
    if channel is None:
        return "failed"
    token = SENDING.set(Sending(delivery_id, kind, row.edit_of, row.edit_external_id))
    try:
        async with conn.begin_nested():  # a statement of prepare that fails rolls back its savepoint alone
            notification = await channel.prepare(conn, notification)
        sent = await asyncio.wait_for(channel.send(notification, target), SEND_TIMEOUT_SECONDS)
    except Exception as exc:
        return await _not_sent(conn, delivery_id, row, kind, exc)
    finally:
        SENDING.reset(token)
    settled = not (row.has_channel and row.decision_open and row.edit_of is None)
    await outbox.delivered(conn, delivery_id, sent, withheld=_withheld(row, notification), settled=settled)
    if row.device_id is not None:
        await push_repository.sent(conn, row.device_id)
    return "delivered"


async def queue_edits(conn: AsyncConnection, batch: int = EDIT_BATCH) -> int:
    queued = await outbox.queue_edits(conn, batch)
    if queued:
        log.info("edits of channel messages queued", extra={"count": queued})
    return queued


async def decision_settled(conn: AsyncConnection) -> None:
    await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)


async def _database_failed(engine, delivery_id: int, exc: SQLAlchemyError) -> str:
    where = {"delivery_id": delivery_id}
    log.warning("notification delivery hit a database error", extra=where, exc_info=exc)
    error = error_text(exc)
    try:
        async with engine.begin() as conn:
            attempts = await outbox.pending_attempts(conn, delivery_id)
            if attempts is None:
                return "failed"
            if attempts + 1 >= runs.MAX_DELIVERY_ATTEMPTS:
                await outbox.failed(conn, delivery_id, error)
                return "failed"
            await outbox.retry(conn, delivery_id, backoff(attempts + 1), error)
            return "retried"
    except SQLAlchemyError:
        log.exception("notification delivery not marked after a database error", extra=where)
        return "failed"


async def deliver_notifications(
    engine, *, config=None, batch: int = DELIVERY_BATCH, blobs: BlobStore | None = None
) -> dict:
    report = {"delivered": 0, "retried": 0, "failed": 0}
    async with engine.begin() as conn:
        await queue_edits(conn)
        due = await outbox.due(conn, batch)
    instances: dict[str, Channel] = {}
    token = PASS_BLOBS.set(blobs)
    try:
        for delivery_id in due:
            try:
                async with engine.begin() as conn:
                    outcome = await _deliver_one(conn, delivery_id, instances, config)
            except SQLAlchemyError as exc:
                outcome = await _database_failed(engine, delivery_id, exc)
            if outcome is not None:
                report[outcome] += 1
    finally:
        PASS_BLOBS.reset(token)
    if report["retried"] or report["failed"]:
        log.warning("notifications delivered", extra=report)
    elif report["delivered"]:
        log.info("notifications delivered", extra=report)
    return report
