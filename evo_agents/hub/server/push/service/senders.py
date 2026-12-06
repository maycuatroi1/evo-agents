"""The Web Push sender of push devices, which the notification delivery job hands each delivery to."""

from __future__ import annotations

import dataclasses
import email.utils
import time
from typing import ClassVar

import httpx
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import push_payload, telegram
from evo_agents.hub.config.sections import VAPID_VARIABLES
from evo_agents.hub.server.notifications.models import (
    ANSWERABLE,
    BACKOFF_SECONDS,
    ChannelGone,
    Outgoing,
    RetryAfter,
    Undeliverable,
)
from evo_agents.hub.server.notifications.repository.channels import rules_of
from evo_agents.hub.server.notifications.service.channels import Channel, channel_class
from evo_agents.hub.server.notifications.service.member_channels import kept_from
from evo_agents.hub.server.push import repository, webpush
from evo_agents.hub.tables.areas.push import KINDS, WEBPUSH

TTL_SECONDS = 24 * 3600
HTTP_TIMEOUT_SECONDS = 20.0
MAX_REASON_CHARS = 200


def device_config(address: str, params: dict | None) -> dict:
    return {**(params or {}), "address": address}


class PushSender(Channel):
    kind: ClassVar[str] = ""

    @classmethod
    def missing(cls, config) -> list[str]:
        return []

    async def prepare(self, conn: AsyncConnection, notification: Outgoing) -> Outgoing:
        if notification.project is None:
            restricted = notification.kind in ANSWERABLE
        else:
            rules = await rules_of(conn, notification.project)
            restricted = kept_from(rules, telegram.RESTRICTED_LEVEL, telegram.RESTRICTED_LOCATION, below=True)
        extra: dict = {
            "restricted": restricted,
            "hide_details": await repository.hides_details(conn, notification.user_id),
        }
        if not restricted and not extra["hide_details"] and notification.decision_id is not None:
            row = await repository.decision_question(conn, notification.decision_id)
            extra["decision"] = None if row is None else {"question": row.question, "options": row.options}
        return dataclasses.replace(notification, extra=extra)

    def public_url(self) -> str | None:
        return getattr(self.config, "public_url", None)

    async def send(self, notification: Outgoing, config: dict) -> str | None:
        return await self.deliver(push_payload.payload(notification, self.public_url()), config)

    async def deliver(self, payload: dict, config: dict) -> str | None:
        raise NotImplementedError


def retry_after(answer: httpx.Response) -> float:
    said = answer.headers.get("retry-after", "").strip()
    if said.isdigit():
        return float(said)
    try:
        return max(1.0, email.utils.parsedate_to_datetime(said).timestamp() - time.time())
    except (TypeError, ValueError):
        return float(BACKOFF_SECONDS)


def _reason(answer: httpx.Response) -> str:
    text = " ".join(answer.text.split())[:MAX_REASON_CHARS]
    return f"the push service answered {answer.status_code}" + (f": {text}" if text else "")


def outcome(answer: httpx.Response) -> str | None:
    status = answer.status_code
    if 200 <= status < 300:
        return answer.headers.get("location")
    if status in (404, 410):
        raise ChannelGone(f"{_reason(answer)}; the device's subscription is gone")
    if status == 429:
        raise RetryAfter(retry_after(answer), _reason(answer))
    if 400 <= status < 500:
        raise Undeliverable(_reason(answer))
    raise RuntimeError(_reason(answer))


class WebPushChannel(PushSender):
    kind = WEBPUSH
    transport: ClassVar[httpx.AsyncBaseTransport | None] = None

    @classmethod
    def missing(cls, config) -> list[str]:
        return list(VAPID_VARIABLES) if config is None else config.webpush_missing()

    def application_server_key(self) -> str | None:
        return None if self.missing(self.config) else webpush.public_key(self.config.vapid_private_key)

    async def deliver(self, payload: dict, config: dict) -> str | None:
        missing = self.missing(self.config)
        if missing:
            raise Undeliverable(f"Web Push is off on this hub: set {', '.join(missing)}")
        endpoint = config.get("address")
        problem = webpush.endpoint_problem(endpoint)
        if problem is not None:
            raise Undeliverable(problem)
        try:
            body = webpush.encrypt(push_payload.encoded(payload), config.get("p256dh"), config.get("auth"))
        except ValueError as exc:
            raise Undeliverable(f"the device's subscription keys do not work: {exc}") from None
        headers = {
            "Authorization": webpush.vapid_authorization(
                endpoint, self.config.vapid_private_key, self.config.push_subject
            ),
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(TTL_SECONDS),
            "Urgency": "high",
        }
        async with httpx.AsyncClient(transport=self.transport, timeout=HTTP_TIMEOUT_SECONDS) as http:
            answer = await http.post(endpoint, content=body, headers=headers)
        return outcome(answer)


def senders_on(config) -> dict[str, bool]:
    found = {}
    for kind in KINDS:
        cls = channel_class(kind)
        found[kind] = cls is not None and issubclass(cls, PushSender) and not cls.missing(config)
    return found
