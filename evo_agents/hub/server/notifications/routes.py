"""The routes of notifications."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import PROJECT_NAME, Login, ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.hub_admin.models.admin import MISSING
from evo_agents.hub.server.notifications.models import (
    MAX_LIST,
    MAX_OFFSET,
    MAX_QUERY_CHARS,
    Attention,
    ChannelKind,
    ChannelLink,
    ChannelLinked,
    ChannelUnlinked,
    NoticeIn,
    Notification,
    NotificationCount,
    NotificationList,
    ProjectNotificationDefaults,
    ProjectNotificationDefaultsIn,
    ReadRequest,
    ReadResult,
    UnreadRequest,
    UnreadResult,
)
from evo_agents.hub.server.notifications.service import admin_channels, channel_tiers, notices, reads
from evo_agents.hub.server.ops.models import views as ops_views
from evo_agents.hub.server.runs.models import MAX_ID, REFUSALS, RunId
from evo_agents.hub.server.security import AdminUser, CurrentUser, admin

router = APIRouter(prefix="/v1/me", tags=["notifications"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})
admin_router = APIRouter(
    prefix="/v1/admin", tags=["admin"], dependencies=[Depends(admin)], responses={401: {"model": ErrorBody}}
)
project_router = APIRouter(prefix="/v1/projects", tags=["notifications"], responses={401: {"model": ErrorBody}})
DEFAULTS_REFUSALS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 422: {"model": ErrorBody}}


@router.get("/notifications", response_model=NotificationList)
async def list_notifications(
    request: Request,
    user: CurrentUser,
    unread: Annotated[bool, Query(description="only the notifications not read yet")] = False,
    kind: Annotated[
        Literal[(*runs.NOTIFICATION_KINDS, runs.ITEM_FILTER)] | None,  # pyright: ignore[reportInvalidTypeForm]
        Query(description="only this kind; item: only the notices that ask you to decide something kept elsewhere"),
    ] = None,
    project: Annotated[str | None, Query(pattern=PROJECT_NAME, description="only this project's")] = None,
    run: Annotated[int | None, Query(ge=1, le=MAX_ID, description="only this run's")] = None,
    q: Annotated[
        str | None, Query(max_length=MAX_QUERY_CHARS, description="only those whose title or body holds these words")
    ] = None,
    handler: Annotated[
        Literal[ops_views.HANDLERS] | None,  # pyright: ignore[reportInvalidTypeForm]
        Query(description="ops: only those the Orchestrator of a default system holds; person: only the others"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
) -> NotificationList:
    """The caller's notifications, open decisions, proposals and items to decide first, then newest first."""
    return await reads.notification_list(
        request.app.state.engine,
        user.user_id,
        unread=unread,
        kind=kind,
        project=project,
        run=run,
        q=q,
        handler=handler,
        limit=limit,
        offset=offset,
    )


@router.get("/notifications/count", response_model=NotificationCount)
async def count_notifications(request: Request, user: CurrentUser) -> NotificationCount:
    """How many of the caller's notifications are unread, and what waits for their answer (``needs_you``)."""
    return await reads.notification_count(request.app.state.engine, request.app.state.cache, user.user_id)


@router.get("/notifications/attention", response_model=Attention)
async def attention_notifications(
    request: Request,
    user: CurrentUser,
    since: Annotated[datetime | None, Query(description="ignored: kept for clients that still send it")] = None,
) -> Attention:
    """What waits for the caller's answer unread, the ``needs_you_unread`` of the count, for the tab title and the app
    badge."""
    return await reads.attention(request.app.state.engine, request.app.state.cache, user.user_id)


@router.post("/notifications/unread", response_model=UnreadResult, responses={422: {"model": ErrorBody}})
async def unread_notifications(request: Request, body: UnreadRequest, user: CurrentUser) -> UnreadResult:
    """Mark notifications of the caller read before unread again, so they stand out in the Inbox and the bell."""
    return await reads.mark_unread(request.app.state.engine, user, body)


@router.post("/notifications/read", response_model=ReadResult, responses={422: {"model": ErrorBody}})
async def read_notifications(request: Request, body: ReadRequest, user: CurrentUser) -> ReadResult:
    """Mark the caller's notifications read: those named, or all of them."""
    return await reads.mark_read(request.app.state.engine, user, body)


@worker_router.post(
    "/runs/{run_id}/notices",
    status_code=201,
    response_model=Notification,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def send_notice(request: Request, run_id: RunId, body: NoticeIn, user: CurrentUser) -> Notification:
    """Notify the owner of a plan run this worker holds: a push or merge into a default branch, say."""
    return await notices.send_notice(request.app.state.engine, user, run_id, body)


@admin_router.put(
    "/users/{login}/channels/{kind}",
    response_model=ChannelLinked,
    responses={**MISSING, 422: {"model": ErrorBody}},
    dependencies=[route_autonomy.K12],
)
async def link_channel(
    request: Request, body: ChannelLink, login: Login, kind: ChannelKind, user: AdminUser
) -> ChannelLinked:
    """Link the channel of ``kind`` of member ``login`` with ``config``, as a hub admin, bound to no session of theirs,
    in place of the one they had."""
    return await admin_channels.link(request.app.state.engine, user, login, kind, body)


@admin_router.delete(
    "/users/{login}/channels/{kind}",
    response_model=ChannelUnlinked,
    responses={**MISSING},
    dependencies=[route_autonomy.K12],
)
async def unlink_channel(request: Request, login: Login, kind: ChannelKind, user: AdminUser) -> ChannelUnlinked:
    """Unlink the channel of ``kind`` of member ``login``, whoever linked it and whatever its session."""
    return await admin_channels.unlink(request.app.state.engine, user, login, kind)


@project_router.get(
    "/{project}/notification-defaults",
    response_model=ProjectNotificationDefaults,
    responses={404: {"model": ErrorBody}},
)
async def show_notification_defaults(
    request: Request, project: ProjectName, user: CurrentUser
) -> ProjectNotificationDefaults:
    """The tier of each kind of notification on each kind of chat channel that the project's members get until they
    choose one, for any member of it."""
    return await channel_tiers.show_defaults(request, user, project)


@project_router.put(
    "/{project}/notification-defaults", response_model=ProjectNotificationDefaults, responses=DEFAULTS_REFUSALS
)
async def set_notification_defaults(
    request: Request, project: ProjectName, body: ProjectNotificationDefaultsIn, user: CurrentUser
) -> ProjectNotificationDefaults:
    """Set tiers of kinds of notification on kinds of chat channel for the project's members, a tier of null going
    back to the hub's; an admin of the project only."""
    return await channel_tiers.set_defaults(request, user, project, body)
