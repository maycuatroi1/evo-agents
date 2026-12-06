"""The image of a group chat: PUT, DELETE and GET /v1/chats/{id}/image."""

from __future__ import annotations

import asyncio
import base64
import hashlib

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats
from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.blobs.core import BlobStoreUnavailable
from evo_agents.hub.server import audit
from evo_agents.hub.server.agents.models.profiles import AVATAR_MAX_BYTES, AVATAR_TYPES, AvatarUpload
from evo_agents.hub.server.agents.service.profiles import media_type
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.blob_store.service.store import fetch_bytes, put_bytes
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.models.images import IMAGE_KIND, UNAVAILABLE
from evo_agents.hub.server.chats.models.views import Chat
from evo_agents.hub.server.chats.repository import images as store
from evo_agents.hub.server.chats.repository.store import write_event
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.views import chat_view
from evo_agents.hub.server.security import Principal


def group(chat: ChatAccess) -> ChatAccess:
    if chat.kind == chats.DIRECT:
        raise HTTPException(
            409,
            f"chat {chat.chat_id} is a direct chat, whose face is its agent's avatar: it takes no image of its own",
        )
    return chat


def image(body: AvatarUpload) -> tuple[bytes, str]:
    data = base64.b64decode(body.data, validate=True)
    if len(data) > AVATAR_MAX_BYTES:
        raise HTTPException(413, f"the image is {len(data)} bytes, over the {AVATAR_MAX_BYTES} a chat's image may have")
    if media_type(data) is None:
        raise HTTPException(
            422, f"a chat's image is a {', '.join(AVATAR_TYPES.values())} image, and this one is none; nothing changed"
        )
    return data, hashlib.sha256(data).hexdigest()


async def check_group(engine: AsyncEngine, user: Principal, chat_id: int) -> None:
    async with UnitOfWork(engine) as conn:
        group(await chat_access(conn, user, chat_id))


async def store_image(blobs, sha256: str, data: bytes) -> None:
    try:
        await asyncio.to_thread(put_bytes, blobs, sha256, data)
    except BlobStoreUnavailable:
        raise HTTPException(503, UNAVAILABLE) from None


async def _change(conn: AsyncConnection, blobs, chat: ChatAccess, user: Principal, image, data: bytes) -> bool:
    old = await store.image_of(conn, chat.chat_id)
    sha256, size = image if image is not None else (None, None)
    if old.image_sha256 == sha256:
        return False
    if sha256 is not None and await blob_gc.revive(conn, [sha256]):
        await asyncio.to_thread(put_bytes, blobs, sha256, data, replace=True)
    await store.set_image(conn, chat.chat_id, sha256, size)
    if old.image_sha256 is not None:
        await blob_gc.forget(conn, {old.image_sha256: (old.image_size, IMAGE_KIND)})
    await write_event(conn, chat.chat_id, chats.IMAGE_CHANGED, {"sha256": sha256, "by": user.login})
    target = f"chat:{chat.chat_id} image:{sha256[:16] if sha256 else 'none'}"
    await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.CHAT_IMAGE, target=target)
    return True


async def change_image(
    engine: AsyncEngine, blobs, chat_id: int, user: Principal, image, data: bytes = b""
) -> tuple[Chat, bool]:
    async with UnitOfWork(engine) as conn:
        await blob_gc.lock_exclusive(conn)  # before the chat's row, so its messages never wait for the lock
        chat = group(await chat_access(conn, user, chat_id, lock=True))
        changed = await _change(conn, blobs, chat, user, image, data)
        return await chat_view(conn, chat), changed


def matches(if_none_match: str | None, etag: str) -> bool:
    if if_none_match is None:
        return False
    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    return "*" in tags or etag in tags


async def image_sha256(engine: AsyncEngine, user: Principal, chat_id: int) -> str:
    async with UnitOfWork(engine) as conn:
        await chat_access(conn, user, chat_id)
        sha256 = (await store.image_of(conn, chat_id)).image_sha256
        if sha256 is None:
            raise HTTPException(404, f"chat {chat_id} has no image: the web draws the faces of its members")
        return sha256


async def image_bytes(blobs, chat_id: int, sha256: str) -> tuple[bytes, str]:
    try:
        data = await asyncio.to_thread(fetch_bytes, blobs, sha256, AVATAR_MAX_BYTES)
    except BlobStoreUnavailable:
        raise HTTPException(503, "the blob store did not answer; try again shortly") from None
    kind = media_type(data or b"")
    if kind is None:
        raise HTTPException(404, f"the image of chat {chat_id} is not in the blob store")
    return data or b"", kind
