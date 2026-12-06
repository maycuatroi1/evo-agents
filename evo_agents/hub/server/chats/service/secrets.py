"""The secret-shaped values of a person's chat message, kept as their secrets."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chat_secrets, chats
from evo_agents.hub.credentials.core import MAX_SECRET_BYTES, MAX_SECRETS_PER_OWNER
from evo_agents.hub.server import audit
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.repository import secrets as store
from evo_agents.hub.server.credentials.models.answers import KIND
from evo_agents.hub.server.credentials.models.sealing import CURRENT, secret_aad
from evo_agents.hub.server.credentials.repository.resolver import add_binding
from evo_agents.hub.server.credentials.repository.secrets import live_secrets, lock_owner, upsert
from evo_agents.hub.server.credentials.service.secrets import audit_target
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)


async def keep(conn: AsyncConnection, chat: ChatAccess, user: Principal, message_id: int, text: str) -> str:
    values = chat_secrets.values(text, MAX_SECRET_BYTES)
    sealer = CURRENT.get()
    names: dict[str, str] = {}
    if values and sealer is not None:
        await lock_owner(conn, user.user_id)
        room = MAX_SECRETS_PER_OWNER - await live_secrets(conn, user.user_id, "")
        names = {value: chat_secrets.secret_name(chat.chat_id, message_id, n) for n, value in enumerate(values, 1)}
        names = dict(list(names.items())[: max(room, 0)])
        if len(chat_secrets.kept_text(text, names).encode()) > chats.MAX_MESSAGE_BYTES:
            names = {}
    until = datetime.now(UTC) + timedelta(days=chat_secrets.KEEP_DAYS)
    for value, name in names.items():
        sealed = sealer.seal(value, secret_aad(user.user_id, name, KIND))  # pyright: ignore[reportOptionalMemberAccess]
        secret_id, _ = await upsert(
            conn,
            user.user_id,
            name,
            kind=KIND,
            env_var=chat_secrets.env_var(name),
            url_prefix=None,
            username=None,
            environment=None,
            sealed=sealed.ciphertext,
            nonce=sealed.nonce,
            key_id=sealed.key_id,
            expires_at=until,
        )
        target = f"{audit_target(secret_id)} chat:{chat.chat_id} message:{message_id}"
        await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_PUT, target=target)
    if values:
        log.info("chat message values kept as secrets", extra={"message_id": message_id, "kept": len(names)})
    kept = chat_secrets.kept_text(text, names)
    if kept != text:
        await store.set_body(conn, message_id, kept)
    return kept


async def lease(conn: AsyncConnection, chat: ChatAccess, user: Principal, text: str, mentions: list[dict]) -> None:
    run_ids = [mention["run_id"] for mention in mentions if mention.get("run_id") is not None]
    names = chat_secrets.references(text)
    if not run_ids or not names:
        return
    projects = await store.run_projects(conn, run_ids, user.user_id)
    for secret_id in await store.live_ids(conn, user.user_id, names) if projects else []:
        for project_id in projects:
            await add_binding(conn, secret_id, project_id, None)
