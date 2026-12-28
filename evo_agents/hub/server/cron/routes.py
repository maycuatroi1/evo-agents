"""The routes of a project's cron jobs (``docs/hub.md``, Cron jobs)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.chats.models.agents import REFUSALS as RUN_REFUSALS
from evo_agents.hub.server.chats.models.members import ChatId
from evo_agents.hub.server.cron.models import (
    REVISION_CONFLICT,
    CronCard,
    CronCreated,
    CronCreateIn,
    CronFireOut,
    CronHookFired,
    CronHookSecret,
    CronJobConflict,
    CronJobDeleted,
    CronJobOut,
    CronJobPause,
    CronJobPut,
    CronJobWritten,
    CronOfferDismiss,
)
from evo_agents.hub.server.cron.service import hooks, offers
from evo_agents.hub.server.cron.service import jobs as service
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import MAX_ID, RunId
from evo_agents.hub.server.security import CurrentUser
from evo_agents.hub.tables.areas.cron import NAME_PATTERN

router = APIRouter(prefix="/v1/projects", tags=["cron-jobs"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})
chats_router = APIRouter(prefix="/v1/chats", tags=["cron-jobs"], responses={401: {"model": ErrorBody}})
hooks_router = APIRouter(prefix=hooks.PATH, tags=["cron-jobs"], responses={401: {"model": ErrorBody}})
HookId = Annotated[str, Path(pattern=hooks.HOOK_ID, description="the webhook's id, as turning it on gave it")]
OfferId = Annotated[int, Path(ge=1, le=MAX_ID, description="the offer's id")]
Name = Annotated[str, Path(min_length=1, max_length=63, pattern=NAME_PATTERN, description="the job's name")]
WRITE_REFUSALS: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorBody},
    404: {"model": ErrorBody},
    409: {"model": CronJobConflict},
    422: {"model": ErrorBody},
}
REFUSALS: dict[int | str, dict[str, Any]] = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


def _conflict(request: Request, exc: service.RevisionConflict) -> JSONResponse:
    body = CronJobConflict(
        error=REVISION_CONFLICT,
        message=exc.message,
        request_id=getattr(request.state, "request_id", None),
        current=exc.current,
    )
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), status_code=409)


@router.get("/{project}/cron-jobs", response_model=list[CronJobOut], responses=REFUSALS)
async def list_cron_jobs(request: Request, project: ProjectName, user: CurrentUser) -> list[CronJobOut]:
    """The cron jobs of the project, by name, with their next fire, last fire and cost in 24 hours."""
    async with request.app.state.engine.connect() as conn:
        return await service.listed(conn, user, project)


@router.get("/{project}/cron-jobs/{name}", response_model=CronJobOut, responses=REFUSALS)
async def show_cron_job(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronJobOut:
    """One cron job."""
    async with request.app.state.engine.connect() as conn:
        return await service.one(conn, user, project, name)


@router.get("/{project}/cron-jobs/{name}/fires", response_model=list[CronFireOut], responses=REFUSALS)
async def cron_job_fires(
    request: Request,
    project: ProjectName,
    name: Name,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=500, description="at most this many fires")] = 50,
) -> list[CronFireOut]:
    """The fires of a cron job, the latest due first."""
    async with request.app.state.engine.connect() as conn:
        return await service.fires(conn, user, project, name, limit)


@router.put("/{project}/cron-jobs/{name}", response_model=CronJobWritten, responses=WRITE_REFUSALS)
async def put_cron_job(request: Request, project: ProjectName, name: Name, body: CronJobPut, user: CurrentUser):
    """Create the cron job, owned by the caller, or store what it starts as its next revision."""
    try:
        written = await service.put(request.app.state.engine, user, project, name, body)
    except service.RevisionConflict as exc:
        return _conflict(request, exc)
    service.stored(project, name, written)
    return written


@router.post("/{project}/cron-jobs/{name}/pause", response_model=CronJobOut, responses=REFUSALS)
async def pause_cron_job(
    request: Request, project: ProjectName, name: Name, body: CronJobPause, user: CurrentUser
) -> CronJobOut:
    """Pause a cron job: it does not fire until resumed."""
    return await service.pause(request.app.state.engine, user, project, name, body.reason)


@router.post("/{project}/cron-jobs/{name}/resume", response_model=CronJobOut, responses=REFUSALS)
async def resume_cron_job(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronJobOut:
    """Resume a paused cron job: it fires from its next minute on."""
    return await service.resume(request.app.state.engine, user, project, name)


@router.post("/{project}/cron-jobs/{name}/run", response_model=CronFireOut, responses=REFUSALS)
async def run_cron_job(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronFireOut:
    """Fire a cron job now: a fire due at this moment, which the hub handles as any fire."""
    fire = await service.fire_now(request.app.state.engine, user, project, name)
    return service.fired(project, name, fire)


@router.post("/{project}/cron-jobs/{name}/hook", response_model=CronHookSecret, responses=WRITE_REFUSALS)
async def enable_cron_hook(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronHookSecret:
    """Turn on the signed inbound webhook of an agent cron job, or rotate its secret: the secret is shown this once."""
    state = request.app.state
    return await hooks.enable(state.engine, state.sealer, state.config, user, project, name)


@router.delete("/{project}/cron-jobs/{name}/hook", response_model=CronJobOut, responses=REFUSALS)
async def disable_cron_hook(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronJobOut:
    """Turn off the job's inbound webhook and forget its secret; its owner or an admin may."""
    return await hooks.disable(request.app.state.engine, user, project, name)


@hooks_router.post(
    "/{hook_id}",
    response_model=CronHookFired,
    status_code=202,
    responses={
        204: {"description": "a GitHub ping: verified and its id kept, it fires nothing"},
        409: {"model": ErrorBody},
        413: {"model": ErrorBody},
    },
)
async def cron_hook_delivery(
    request: Request,
    hook_id: HookId,
    timestamp: Annotated[str | None, Header(alias="X-Evo-Timestamp", description="unix seconds")] = None,
    delivery: Annotated[str | None, Header(alias="X-Evo-Delivery", description="unique per delivery")] = None,
    signature: Annotated[
        str | None, Header(alias="X-Evo-Signature", description="sha256=<hex HMAC-SHA256 of timestamp.body>")
    ] = None,
    github_event: Annotated[
        str | None, Header(alias="X-GitHub-Event", description="GitHub's event name: a ping fires nothing")
    ] = None,
    github_delivery: Annotated[
        str | None, Header(alias="X-GitHub-Delivery", description="GitHub's id of the delivery, without X-Evo-*")
    ] = None,
    github_signature: Annotated[
        str | None,
        Header(alias="X-Hub-Signature-256", description="GitHub's sha256=<hex HMAC-SHA256 of body>, without X-Evo-*"),
    ] = None,
) -> CronHookFired | Response:
    """A signed delivery fires the job as run now does; every bad, stale or replayed delivery gets the same 401.

    It is signed with the X-Evo-* headers or, when it sends no X-Evo-Signature, as GitHub signs its webhooks; a
    GitHub ping is checked the same way and answered 204 with no fire."""
    too_large = HTTPException(413, f"a delivery takes at most {hooks.MAX_BODY_BYTES} bytes")
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > hooks.MAX_BODY_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > hooks.MAX_BODY_BYTES:
            raise too_large
    state = request.app.state
    if signature is None and github_signature is not None:
        fired = await hooks.deliver_github(
            state.engine, state.sealer, hook_id, github_event, github_delivery, github_signature, bytes(body)
        )
        return Response(status_code=204) if fired is None else fired
    return await hooks.deliver(state.engine, state.sealer, hook_id, timestamp, delivery, signature, bytes(body))


@router.delete("/{project}/cron-jobs/{name}", response_model=CronJobDeleted, responses=REFUSALS)
async def delete_cron_job(request: Request, project: ProjectName, name: Name, user: CurrentUser) -> CronJobDeleted:
    """Delete a cron job with its fires; its runs stay."""
    await service.delete(request.app.state.engine, user, project, name)
    return CronJobDeleted(project=project, deleted=name)


@worker_router.post(
    "/runs/{run_id}/cron-jobs",
    response_model=CronCreated,
    status_code=201,
    responses={403: {"model": ErrorBody}, **RUN_REFUSALS},
)
async def create_from_run(request: Request, run_id: RunId, body: CronCreateIn, user: CurrentUser) -> CronCreated:
    """The agent of this chat run makes a cron job of kind agent in its chat, or offers it in its thread."""
    return await offers.create_for_run(request.app.state.engine, user, run_id, body)


OFFER_REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}


@chats_router.post("/{chat_id}/cron-offers/{offer_id}/create", response_model=CronCard, responses=OFFER_REFUSALS)
async def accept_offer(request: Request, chat_id: ChatId, offer_id: OfferId, user: CurrentUser) -> CronCard:
    """Create the offered cron job exactly as the card shows it, owned by the caller."""
    return await offers.accept(request.app.state.engine, user, chat_id, offer_id)


@chats_router.post("/{chat_id}/cron-offers/{offer_id}/dismiss", response_model=CronCard, responses=OFFER_REFUSALS)
async def dismiss_offer(
    request: Request, chat_id: ChatId, offer_id: OfferId, body: CronOfferDismiss, user: CurrentUser
) -> CronCard:
    """Close the offer: dismissed, or linked to the job the caller made from it through the job dialog."""
    return await offers.dismiss(request.app.state.engine, user, chat_id, offer_id, body)
