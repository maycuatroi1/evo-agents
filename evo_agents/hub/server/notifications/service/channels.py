"""The channels a notification goes out on: the Channel strategy and the hub's own classes."""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import cast

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.plugin.calls import core_registry, load
from evo_agents.hub.server.notifications.models import MAX_ERROR_CHARS, WEB, Outgoing, Sending
from evo_agents.hub.tables.areas.push import APNS, FCM, WEBPUSH

log = logging.getLogger(__name__)

PASS_BLOBS: ContextVar[BlobStore | None] = ContextVar("notification_pass_blobs", default=None)

SENDING: ContextVar[Sending | None] = ContextVar("notification_sending", default=None)


class Channel:
    needs_session = False

    def __init__(self, config=None):
        self.config = config

    async def prepare(self, conn: AsyncConnection, notification: Outgoing) -> Outgoing:
        return notification

    async def send(self, notification: Outgoing, config: dict) -> str | None:
        raise NotImplementedError


class WebChannel(Channel):
    async def send(self, notification: Outgoing, config: dict) -> str | None:
        return None


CHANNELS: dict[str, type[Channel] | str] = {
    WEB: WebChannel,
    WEBPUSH: "evo_agents.hub.server.push.service.senders:WebPushChannel",
    APNS: "evo_agents.hub.server.push.service.native:ApnsChannel",
    FCM: "evo_agents.hub.server.push.service.native:FcmChannel",
}


def error_text(exc: BaseException) -> str:
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text[:MAX_ERROR_CHARS]


def loaded_class(kind: str) -> tuple[type[Channel] | None, str]:
    if kind in CHANNELS:
        named = CHANNELS[kind]
        if not isinstance(named, str):
            return named, ""
        try:
            return cast("type[Channel]", load(named)), ""
        except Exception as exc:
            log.warning("notification channel not loaded", extra={"channel": kind}, exc_info=True)
            return None, f"the class of channels of kind {kind} ({named}) did not load: {error_text(exc)}"
    contributed = core_registry().contributions("channels")
    found = next(
        ((manifest, item) for manifest, item in contributed if item["name"] == kind and "python" in item), None
    )
    if found is None:
        return None, f"the hub has no class for channels of kind {kind}"
    manifest, item = found
    try:
        return cast("type[Channel]", load(item["python"])), ""
    except Exception as exc:
        log.warning("core plugin channel not loaded", extra={"contribution": f"{manifest.id}:{kind}"}, exc_info=True)
        return None, f"the class of channels of kind {kind} (plugin {manifest.id}) did not load: {error_text(exc)}"


def channel_class(kind: str) -> type[Channel] | None:
    return loaded_class(kind)[0]
