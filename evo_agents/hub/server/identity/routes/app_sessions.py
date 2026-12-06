"""App sessions: a first-party app signs its own users in as hub members."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Path, Request, Response

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.app_sessions import (
    APP_NAME,
    AppSessionRequest,
    AuthApp,
    AuthAppCreate,
    AuthAppCreated,
)
from evo_agents.hub.server.identity.models.app_sessions import REFUSED as REFUSED
from evo_agents.hub.server.identity.models.app_sessions import SIGNATURE_HEADER as SIGNATURE_HEADER
from evo_agents.hub.server.identity.models.app_sessions import TIMESTAMP_HEADER as TIMESTAMP_HEADER
from evo_agents.hub.server.identity.models.app_sessions import WINDOW as WINDOW
from evo_agents.hub.server.identity.models.auth import NO_STORE, SignedIn
from evo_agents.hub.server.identity.service import app_sessions as service
from evo_agents.hub.server.identity.service.app_sessions import signature as signature
from evo_agents.hub.server.security import AdminUser

router = APIRouter(prefix="/v1/auth", tags=["auth"])
admin_router = APIRouter(prefix="/v1/admin/auth-apps", tags=["admin"])
AppName = Annotated[str, Path(pattern=APP_NAME)]


def _sealer(request: Request) -> Sealer:
    sealer = request.app.state.sealer
    if sealer is None:
        config: HubConfig = request.app.state.config
        missing = ", ".join(config.credentials_missing()) or "EVO_HUB_SECRETS_KEY"
        raise HTTPException(503, f"app sessions need the hub's secrets key: set {missing}")
    return sealer


@router.post(
    "/app-session",
    status_code=201,
    response_model=SignedIn,
    responses={401: {"model": ErrorBody}, 409: {"model": ErrorBody}, 503: {"model": ErrorBody}},
)
async def app_session(
    request: Request,
    response: Response,
    body: AppSessionRequest,
    timestamp: Annotated[str | None, Header(alias=TIMESTAMP_HEADER)] = None,
    given: Annotated[str | None, Header(alias=SIGNATURE_HEADER)] = None,
) -> SignedIn:
    """Trade the identity an app's sign-in gives a person for a session of that member, sent as Bearer."""
    sealer, config = _sealer(request), request.app.state.config
    raw = await request.body()
    signed = await service.app_session(request.app.state.engine, sealer, config, body, raw, timestamp, given)
    response.headers.update(NO_STORE)
    return signed


@admin_router.get("", response_model=list[AuthApp], responses={403: {"model": ErrorBody}})
async def list_apps(request: Request, user: AdminUser) -> list[AuthApp]:
    """The apps registered, revoked ones too, without their secrets."""
    return await service.list_apps(request.app.state.engine)


@admin_router.post(
    "",
    status_code=201,
    response_model=AuthAppCreated,
    responses={403: {"model": ErrorBody}, 409: {"model": ErrorBody}, 503: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def create_app(request: Request, response: Response, body: AuthAppCreate, user: AdminUser) -> AuthAppCreated:
    """Register an app that signs its users in; its secret is in this answer alone."""
    sealer = _sealer(request)
    created = await service.create_app(request.app.state.engine, sealer, body.name, user)
    response.headers.update(NO_STORE)
    return created


@admin_router.delete(
    "/{name}",
    status_code=204,
    response_class=Response,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def revoke_app(request: Request, name: AppName, user: AdminUser) -> Response:
    """Revoke an app: it signs nobody in again, and every session it opened ends now."""
    await service.revoke_app(request.app.state.engine, name, user)
    return Response(status_code=204)
