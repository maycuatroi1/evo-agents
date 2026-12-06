"""A message stored in a group chat and handed on to plugins, bridges and streams."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.build.queue import queue_if_configured
from evo_agents.hub.kg.sources import plugins as kg_sources
from evo_agents.hub.plugin import events as plugin_events
from evo_agents.hub.server.chats.models.access import ChatAccess
from evo_agents.hub.server.chats.repository import bridge_events as chat_bridge_events
from evo_agents.hub.server.chats.repository import store


async def insert_message(
    conn: AsyncConnection,
    chat: ChatAccess,
    body: str,
    *,
    thread_root_id: int | None,
    author_user_id: int | None = None,
    author_profile_id: int | None = None,
    run_id: int | None = None,
    via: str | None = None,
    via_bridge: int | None = None,
    from_output_id: int | None = None,
    copied_from_id: int | None = None,
    guest_name: str | None = None,
) -> tuple[int, int]:
    message_id, seq = await store.message_row(
        conn,
        chat,
        body,
        thread_root_id=thread_root_id,
        author_user_id=author_user_id,
        author_profile_id=author_profile_id,
        run_id=run_id,
        via=via,
        from_output_id=from_output_id,
        copied_from_id=copied_from_id,
        guest_name=guest_name,
    )
    by = "person" if author_user_id is not None else "agent" if author_profile_id is not None else "hub"
    by = "guest" if guest_name is not None else by
    said = {"chat_id": chat.chat_id, "message_id": message_id, "seq": seq, "thread_root_id": thread_root_id, "by": by}
    for project in chat.projects:
        await plugin_events.emit(conn, "chat.message", project.id, {**said, "run_id": run_id})
        if await kg_sources.reads_chats(conn, project.id):
            await queue_if_configured(JobQueue.in_transaction(), conn, project.id, project.name)
    projects = [project.id for project in chat.projects]
    await chat_bridge_events.message(
        conn, chat.chat_id, {**said, "run_id": run_id}, projects=projects, via_bridge=via_bridge
    )
    return message_id, seq
