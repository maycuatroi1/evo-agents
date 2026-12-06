"""The group chats an isolated plugin posts in and reads with its token (``docs/plugins.md``, Messages of a plugin)."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.chats.models.members import ChatId
from evo_agents.hub.server.chats.models.messages import MAX_PAGE, PAGE
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plugin_api.models.chats import PluginChatMessage, PluginMessageIn, PluginThread
from evo_agents.hub.server.plugin_api.service import chats
from evo_agents.hub.server.runs.models import MAX_ID

log = logging.getLogger(__name__)

REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (401, 403, 404, 422)}

router = APIRouter(prefix="/v1/plugin-api", tags=["plugin api"], responses={401: {"model": ErrorBody}})


@router.post(
    "/projects/{project}/chats/{chat_id}/messages",
    status_code=201,
    response_model=PluginChatMessage,
    responses=REFUSALS,
)
async def post_message(request: Request, project: ProjectName, chat_id: ChatId, body: PluginMessageIn):
    """Post a message to the chat in the name of the admin who granted the plugin its permissions, in the thread of
    ``reply_to`` when given, as their own message goes."""
    plugin, message = await chats.post(request.app.state.engine, request, project, chat_id, body)
    log.info(
        "plugin chat message sent",
        extra={"project": project, "plugin": plugin, "chat_id": chat_id, "message_id": message.id},
    )
    return message


@router.get("/projects/{project}/chats/{chat_id}/messages", response_model=PluginThread, responses=REFUSALS)
async def read_thread(
    request: Request,
    project: ProjectName,
    chat_id: ChatId,
    thread: Annotated[int, Query(ge=1, le=MAX_ID, description="a message of the thread, its first or a reply")],
    before: Annotated[int | None, Query(ge=1, le=MAX_ID, description="messages before this seq")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = PAGE,
) -> PluginThread:
    """The latest ``limit`` messages of the thread of message ``thread`` before ``before``, oldest first."""
    return await chats.thread(request.app.state.engine, request, project, chat_id, thread, before, limit)


__all__ = ["router"]
