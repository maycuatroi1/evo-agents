"""The notices of group chats: mentions and new chats."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chats
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.repository import bridges
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

EXCERPT_CHARS = 1000


async def notice_mention(conn: AsyncConnection, chat: ChatAccess, user_id: int, message_id: int, body: str) -> int:
    if chat.restricted:
        title, text = f"You were mentioned in chat {chat.title}", None
    else:
        title = f"{chat.login} mentioned you in chat {chat.title}"
        text = body if len(body) <= EXCERPT_CHARS else body[: EXCERPT_CHARS - 3].rstrip() + "..."
    return await NOTIFIER.notify(
        conn,
        user_id=user_id,
        kind="notice",
        notice_kind=chats.NOTICE_MENTION_BRIDGE
        if await bridges.chat_bridged(conn, chat.chat_id)
        else chats.NOTICE_MENTION,
        title=title,
        body=text,
        project_id=chat.notice_project,
        details={"chat_id": chat.chat_id, "message_id": message_id},
        link=chats.chat_link(chat.chat_id, message_id),
    )


async def notice_added(conn: AsyncConnection, chat: ChatAccess, user_id: int) -> int:
    title = f"You were added to chat {chat.title}" if chat.restricted else f"{chat.login} added you to {chat.title}"
    return await NOTIFIER.notify(
        conn,
        user_id=user_id,
        kind="notice",
        notice_kind=chats.NOTICE_ADDED,
        title=title,
        project_id=chat.notice_project,
        details={"chat_id": chat.chat_id},
        link=chats.chat_link(chat.chat_id),
    )
