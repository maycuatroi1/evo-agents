"""What happens in a group chat as its members read it: the events page and the live stream."""

from __future__ import annotations

from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from evo_agents.hub.server.base.routing import JSON_ERROR, StreamRoute
from evo_agents.hub.server.chats.models.events import MAX_EVENTS_PAGE, PROGRESS_PARAM, STREAM_BATCH, STREAM_TOKEN_ENDED
from evo_agents.hub.server.chats.models.members import REFUSALS, ChatId
from evo_agents.hub.server.chats.models.views import ChatEvents, ChatProgress, ChatProgressNow
from evo_agents.hub.server.chats.service.access import check_access
from evo_agents.hub.server.chats.service.events import ChatLooks, ChatStreams, chat_events
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import MAX_ID
from evo_agents.hub.server.security import CurrentUser, Principal

__all__ = ["STREAM_POLL_SECONDS", "STREAM_TOKEN_ENDED", "router", "stream_router"]

STREAM_POLL_SECONDS = 5.0

router = APIRouter(prefix="/v1/chats", tags=["chats"], responses={401: {"model": ErrorBody}})
stream_router = APIRouter(
    prefix="/v1/chats",
    tags=["chats"],
    route_class=StreamRoute,
    responses={401: {"description": "Unauthorized", **JSON_ERROR}},
)


@router.get("/{chat_id}/events", response_model=ChatEvents, responses=REFUSALS)
async def list_events(
    request: Request,
    chat_id: ChatId,
    user: CurrentUser,
    after: Annotated[int, Query(ge=0, le=MAX_ID, description="the seq the events start after")] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_EVENTS_PAGE)] = MAX_EVENTS_PAGE,
    progress: Annotated[bool, Query(description=PROGRESS_PARAM)] = False,
) -> ChatEvents:
    """The chat's events after ``after``, oldest first; ``more`` when there are later ones. With ``progress``, the
    progress of the agents' runs on their way under the messages they took, as the reader may read them."""
    return await chat_events(request.app.state.engine, user, chat_id, after, limit, progress=progress)


async def _streamed_chat(request: Request, chat_id: ChatId, user: CurrentUser) -> tuple[int, Principal]:
    await check_access(request.app.state.engine, user, chat_id)
    return chat_id, user


@stream_router.get(
    "/{chat_id}/stream",
    response_class=EventSourceResponse,
    responses={403: {"description": "Forbidden", **JSON_ERROR}, 404: {"description": "Not Found", **JSON_ERROR}},
)
async def stream(
    request: Request,
    followed: Annotated[tuple[int, Principal], Depends(_streamed_chat)],
    last_event_id: Annotated[
        int | None, Header(alias="Last-Event-ID", ge=0, le=MAX_ID, description="sent by a reconnecting client")
    ] = None,
    after: Annotated[int, Query(ge=0, le=MAX_ID, description="where a first connection starts")] = 0,
    progress: Annotated[bool, Query(description=PROGRESS_PARAM)] = False,
) -> AsyncIterable[ServerSentEvent]:
    """The chat's events as server-sent events, each with its seq as id; an ``end`` event once the reader may no
    longer read the chat. A ``: ping`` comment keeps an idle stream open. With ``progress``, a ``progress`` event too
    (``ChatProgressNow``, no id): at once, then each time the progress of the agents' runs under their messages
    changed. The stream of a run's token (``runs.service.access``) ends once the token no longer holds, which each look checks
    (``security.still_live``)."""
    chat_id, user = followed
    streams: ChatStreams = request.app.state.chat_streams
    streams.start()
    looks = ChatLooks(request.app.state.engine, user, chat_id, progress=progress)
    seen = last_event_id if last_event_id is not None else after
    sent: list[ChatProgress] | None = None
    with streams.subscribe(chat_id) as wakeup:
        while True:
            refusal, events, last, now = await looks.after(seen)
            if refusal is not None:
                yield ServerSentEvent(event="end", data={"reason": refusal, "last_seq": seen})
                return
            for event in events:
                yield ServerSentEvent(data=event, id=str(event.seq))
            if progress and now != sent:
                yield ServerSentEvent(event="progress", data=ChatProgressNow(progress=now or []))
                sent = now
            full = last - seen >= STREAM_BATCH
            seen = last
            if not full:
                await wakeup.wait(STREAM_POLL_SECONDS)
