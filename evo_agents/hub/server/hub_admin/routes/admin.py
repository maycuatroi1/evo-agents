"""Hub administration, for the hub admins only: users, grants, what needs an admin, row counts,
and the retention of built graphs. (The admins of a self-managed project give grants on it through
``evo_agents.hub.server.project_registry.routes.project_admin``.)

PUT /v1/admin/users/{login}/admin makes a member a hub admin beside those EVO_HUB_ADMINS lists (users.admin_granted_at,
revision 0288), and DELETE takes it back; neither takes the flag from a login the config lists, which wins, nor from
the last hub admin. Each change writes the audit row ``user.admin``. A credential the api process holds
(``security.HELD_TTL``) is read again once the change commits.

GET /v1/admin/overview answers what an admin may have to act on, in one read: members and how many were seen lately,
tokens about to expire or long unused, the grants of each project, the bytes the blob store holds and the objects
waiting to leave it, graph builds that failed lately, offline workers, and the audit rows of the last day. Each count
names its window, so the web says it without knowing the hub's settings, and the token counts use the same conditions
as GET /v1/admin/tokens?state=expiring and ?state=unused, which list them. GET /v1/admin/stats counts the rows of every
table, for diagnostics.

A grant gives a login a role on a project (reader, writer or admin) and the highest level of that project's label
ladder it may see. The ladder is the project's own, as ``evo_agents.schema.policy.Policy`` reads it from the levels
registered with the project, so a max level outside it is refused. A login that has not signed in yet can be
granted: its users row waits for the first sign-in, which claims it. Granting and revoking add an audit row
naming the project, the login and the role, never anything the grant gives access to. Revoking a grant, or lowering it
to reader, gives back the credential leases still out of every run the member dispatched in the project
(``credentials.end_member_leases``), whose worker can no longer ask for them.

POST /v1/admin/kg/prune runs the retention of built graphs now (``evo_agents.hub.kg.build.prune``), as the worker does every
hour: for one project or every one, keeping the artifacts of the ``keep`` newest graphs of each (default
EVO_HUB_KG_KEEP_ARTIFACTS). With ``dry_run`` it answers what it would delete and changes nothing.

GET /v1/admin/logs answers the newest lines of a service's log files (``evo_agents.hub.log_files``), which outlive a
recreated container, secrets masked, with an audit row per read (``service.logs``).

POST /v1/admin/kg/scrub reads a page of a project's built graphs and source blobs and answers those holding a secret,
never a value, and POST /v1/admin/kg/scrub/purge deletes the old ones of them (``evo_agents.hub.server.kg.repository.scrub``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from evo_agents.hub.blobs.core import BlobStoreUnavailable
from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import PROJECT_NAME, Login, ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.hub_admin.models.admin import (
    ADMIN_REFUSALS,
    MISSING,
    SHA256,
    AdminOverview,
    Grant,
    GrantRequest,
    KgPruned,
    PruneRequest,
    UserAdmin,
    UserRow,
)
from evo_agents.hub.server.hub_admin.models.logs import (
    DEFAULT_LIMIT,
    DEFAULT_SINCE,
    MAX_GREP,
    MAX_LIMIT,
    SINCE,
    LogLines,
    LogService,
)
from evo_agents.hub.server.hub_admin.service import admin as service
from evo_agents.hub.server.hub_admin.service import logs as log_service
from evo_agents.hub.server.kg.repository import scrub as kg_scrub
from evo_agents.hub.server.paging import PAGED, WHOLE, Paging
from evo_agents.hub.server.security import AdminUser, admin

router = APIRouter(
    prefix="/v1/admin", tags=["admin"], dependencies=[Depends(admin)], responses={401: {"model": ErrorBody}}
)


class ScrubRequest(BaseModel):
    project: str = Field(pattern=PROJECT_NAME)
    after: str | None = Field(None, pattern=SHA256, description="next of the page before; left out for the first page")
    limit: int = Field(
        kg_scrub.DEFAULT_LIMIT, ge=1, le=kg_scrub.MAX_LIMIT, description="objects this page reads at most"
    )


class ScrubPurgeRequest(BaseModel):
    project: str = Field(pattern=PROJECT_NAME)
    sha256: list[Annotated[str, Field(pattern=SHA256)]] = Field(
        min_length=1, max_length=kg_scrub.MAX_PURGE, description="hashes a scan found old"
    )


@router.get("/users", response_model=list[UserRow], responses={403: {"model": ErrorBody}, **PAGED})
async def users(request: Request, page: Paging = WHOLE) -> list[UserRow]:
    return await service.users(request.app.state.engine, request.app.state.config, page)


@router.put(
    "/users/{login}/admin", response_model=UserAdmin, responses=ADMIN_REFUSALS, dependencies=[route_autonomy.K12]
)
async def make_admin(request: Request, login: Login, user: AdminUser) -> UserAdmin:
    """Make ``login`` a hub admin, beside those EVO_HUB_ADMINS lists."""
    state = request.app.state
    return await service.set_admin(state.engine, state.config, user, login, True)


@router.delete(
    "/users/{login}/admin", response_model=UserAdmin, responses=ADMIN_REFUSALS, dependencies=[route_autonomy.K12]
)
async def unmake_admin(request: Request, login: Login, user: AdminUser) -> UserAdmin:
    """Take back the hub admin a hub admin made of ``login``: 409 for a login EVO_HUB_ADMINS lists, or the last admin."""
    state = request.app.state
    return await service.set_admin(state.engine, state.config, user, login, False)


async def revoke_taken(request: Request, run_ids: list[int]) -> None:
    """Revoke at GitHub the tokens of the leases a grant taken back gave back (``service.take_back_leases``); the
    route of a self-managed project's admin gives the leases back as well."""
    await service.revoke_taken(request.app.state, run_ids)


@router.put(
    "/projects/{project}/grants/{login}",
    response_model=Grant,
    responses={**MISSING, 422: {"model": ErrorBody}},
    dependencies=[route_autonomy.K12],
)
async def grant(request: Request, body: GrantRequest, project: ProjectName, login: Login, user: AdminUser) -> Grant:
    """Give ``login`` a role on ``project``, or change the one it has."""
    given, taken = await service.grant(request.app.state.engine, user, project, login, body)
    await revoke_taken(request, taken)
    return given


@router.delete(
    "/projects/{project}/grants/{login}",
    status_code=204,
    response_class=Response,
    responses=MISSING,
    dependencies=[route_autonomy.K12],
)
async def revoke(request: Request, project: ProjectName, login: Login, user: AdminUser) -> Response:
    """Take away the role ``login`` has on ``project``."""
    taken = await service.revoke(request.app.state.engine, user, project, login)
    await revoke_taken(request, taken)
    return Response(status_code=204)


@router.get("/stats", response_model=dict[str, int], responses={403: {"model": ErrorBody}})
async def stats(request: Request) -> dict[str, int]:
    """The number of rows of every hub table, by table name; tables added by later revisions show up by themselves."""
    return await service.stats(request.app.state.engine)


@router.get("/overview", response_model=AdminOverview, responses={403: {"model": ErrorBody}})
async def overview(request: Request) -> AdminOverview:
    """What may need an admin: members, tokens to rotate, grants by project, storage, failed graph builds, offline
    workers and the last day of the audit trail."""
    return await service.overview(request.app.state.engine)


@router.get("/logs", response_model=LogLines, responses={403: {"model": ErrorBody}, 503: {"model": ErrorBody}})
async def logs(
    request: Request,
    user: AdminUser,
    service: Annotated[LogService, Query(description="the hub service whose log files to read")],
    since: Annotated[
        str, Query(pattern=SINCE, description="how far back: 30m, 72h or 7d, at most 14d")
    ] = DEFAULT_SINCE,
    grep: Annotated[
        str | None, Query(min_length=1, max_length=MAX_GREP, description="keep the lines holding this text, any case")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT, description="the newest lines to answer at most")] = DEFAULT_LIMIT,
) -> LogLines:
    """The newest lines a service logged within ``since``, from the files of every process of it, oldest first."""
    return await log_service.read(request.app.state.engine, user, service, since, grep, limit)


@router.post("/kg/prune", response_model=KgPruned, responses={**MISSING, 503: {"model": ErrorBody}})
async def prune_kg(request: Request, body: PruneRequest, user: AdminUser) -> KgPruned:
    """Delete the artifacts of graphs older than each project's ``keep`` newest; the builds keep their records."""
    from evo_agents.hub.kg.build.prune import UnknownProject, prune

    state = request.app.state
    if state.blobs is None:
        missing = ", ".join(state.config.blob_store_missing())
        raise HTTPException(503, f"the blob store is not configured on this hub: set {missing}")
    keep = body.keep or state.config.kg_keep_artifacts
    try:
        report = await prune(
            state.engine,
            state.blobs,
            keep,
            body.project,
            dry_run=body.dry_run,
            graph_files=body.graph_files,
            actor_id=user.user_id,
            token_id=user.token_id,
        )
    except UnknownProject as exc:
        raise HTTPException(404, f"{exc}: run `evo-agents hub project register`") from None
    except BlobStoreUnavailable:
        raise HTTPException(
            503,
            "the blob store did not answer: the builds were marked and their artifacts wait to be deleted by the next "
            "prune",
        ) from None
    return KgPruned(**report.to_json())


@router.post("/kg/scrub", response_model=kg_scrub.ScrubPage, responses={**MISSING, 503: {"model": ErrorBody}})
async def scrub_kg(request: Request, body: ScrubRequest) -> kg_scrub.ScrubPage:
    """Read a page of a project's built graphs and source blobs and say which hold a secret; changes nothing."""
    return await kg_scrub.scan(request.app.state, body.project, body.after, body.limit)


@router.post("/kg/scrub/purge", response_model=kg_scrub.ScrubPurged, responses={**MISSING, 503: {"model": ErrorBody}})
async def purge_kg_secrets(request: Request, body: ScrubPurgeRequest, user: AdminUser) -> kg_scrub.ScrubPurged:
    """Delete the old graphs and source blobs of ``sha256`` that hold a secret; the others stay, with the reason."""
    return await kg_scrub.purge(request.app.state, body.project, body.sha256, user)
