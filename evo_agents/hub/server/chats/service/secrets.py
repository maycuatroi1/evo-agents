"""The secret-shaped values of a person's chat message, kept as their secrets (``evo_agents.hub.chat_secrets``).

``keep`` runs once the message is stored (``chats.service.messages.deliver_message``): each value becomes a secret of
kind env of the sender named ``chat-<chat>-<message>-<n>``, setting ``CHAT_SECRET_<chat>_<message>_<n>``, ending
``chat_secrets.KEEP_DAYS`` days later and bound to no project yet; one audit row secret.put each, naming the secret by
id and the message, never the value. The message's stored text has ``[secret:NAME]`` in place of each value, and
``***`` in place of what else looks like a secret, so its thread, the run's title and inbox, the notices and the
knowledge graph never hold a value. ``lease`` then binds each secret of the sender that the message refers to, to the
project of each run it started or woke for them, on any of their workers: the run is leased it as it is leased any env
secret of its owner bound to its project, and a later message naming it binds it to the projects of its runs too. A
message is never refused for a value: when the hub keeps no secrets (no EVO_HUB_SECRETS_KEY, or no request to take
the key from) or the sender keeps MAX_SECRETS_PER_OWNER secrets already, the value is masked and nothing is kept.
"""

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
    """Keep the values of ``text``, message ``message_id`` of ``user`` in ``chat``, as their secrets (see the module);
    the text the hub stores, which it writes in place of the message's when it differs from ``text``. The values are
    masked instead when their references would make the text longer than a message may be."""
    values = chat_secrets.values(text, MAX_SECRET_BYTES)
    sealer = CURRENT.get()
    names: dict[str, str] = {}
    if values and sealer is not None:
        await lock_owner(conn, user.user_id)  # one write of a member's secrets at a time, as PUT /v1/secrets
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
    """Bind the live secrets of ``user`` that ``text``, their message in ``chat``, refers to (the message's own, or
    one they wrote before, in this chat or another), to the project of each run its ``mentions`` started or woke for
    them (a mention's ``run_id``), on any of their workers. Another member's reference binds none of theirs."""
    run_ids = [mention["run_id"] for mention in mentions if mention.get("run_id") is not None]
    names = chat_secrets.references(text)
    if not run_ids or not names:
        return
    projects = await store.run_projects(conn, run_ids, user.user_id)
    for secret_id in await store.live_ids(conn, user.user_id, names) if projects else []:
        for project_id in projects:
            await add_binding(conn, secret_id, project_id, None)  # its other bindings kept
