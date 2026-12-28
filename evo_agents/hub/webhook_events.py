"""The events a project outbound webhooks take, their outbox and their delivery (``docs/hub.md``, section
"Outbound webhooks")."""

from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import jobs
from evo_agents.hub.tables import core as tables

EVENTS = ("run.state", "task.result", "chat.message", "curator.proposal")
STATES = ("pending", "delivered", "failed")
MAX_URL_CHARS = 2048
MAX_ERROR_CHARS = 2000
MAX_ATTEMPTS = 8
BACKOFF_SECONDS = 60
BACKOFF_MAX_SECONDS = 3600
KEEP_DAYS = 14
EVENT_HEADER = "X-Evo-Event"
DELIVERY_HEADER = "X-Evo-Delivery"
TIMESTAMP_HEADER = "X-Evo-Timestamp"
SIGNATURE_HEADER = "X-Evo-Signature"
USER_AGENT = "evo-agents-hub-webhooks"


def webhook_aad(webhook_id: int) -> bytes:
    return f"project-webhook:{webhook_id}".encode()


def signature(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def body_signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def enqueue(conn: AsyncConnection, event: str, project_id: int | None, payload: dict) -> int:
    if project_id is None or event not in EVENTS:
        return 0
    h = tables.project_webhooks
    query = select(h.c.id).where(h.c.project_id == project_id, h.c.active, h.c.events.contains([event]))
    ids = (await conn.execute(query.order_by(h.c.id))).scalars().all()
    if not ids:
        return 0
    rows = [{"webhook_id": webhook_id, "event": event, "payload": payload} for webhook_id in ids]
    await conn.execute(insert(tables.webhook_deliveries), rows)
    await jobs.soon(jobs.DELIVER_WEBHOOKS, conn)
    return len(ids)


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_SECONDS * 2 ** max(0, attempts - 1), BACKOFF_MAX_SECONDS))
