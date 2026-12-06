"""Signing in from the CLI, signing out, and who the caller is."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE, AuthConfig, GitHubLogin, SignedIn, WhoAmI
from evo_agents.hub.server.identity.service import auth as service
from evo_agents.hub.server.identity.service.auth import sign_out
from evo_agents.hub.server.security import WEB, CurrentUser, delete_session_cookie

router = APIRouter(prefix="/v1/auth", tags=["auth"])


@router.get("/config", response_model=AuthConfig, responses={503: {"model": ErrorBody}})
async def auth_config(request: Request) -> AuthConfig:
    config: HubConfig = request.app.state.config
    if not config.github_client_id:
        raise HTTPException(503, "sign-in is not configured on this hub (EVO_HUB_GITHUB_CLIENT_ID is not set)")
    return AuthConfig(github_client_id=config.github_client_id, web_login=not config.web_login_missing())


@router.post(
    "/github",
    status_code=201,
    response_model=SignedIn,
    responses={401: {"model": ErrorBody}, 502: {"model": ErrorBody}},
)
async def github_login(body: GitHubLogin, request: Request, response: Response) -> SignedIn:
    """Trade the GitHub token of the CLI's device flow for a machine token of the hub."""
    config: HubConfig = request.app.state.config
    github = request.app.state.github
    host = body.host.strip()
    if not host:
        raise HTTPException(422, "host must name the machine")
    signed = await service.github_login(request.app.state.engine, config, github, body.github_token, host)
    response.headers.update(NO_STORE)
    return signed


@router.get("/whoami", response_model=WhoAmI, responses={401: {"model": ErrorBody}})
async def whoami(request: Request, user: CurrentUser) -> WhoAmI:
    return await service.whoami(request.app.state.engine, user)


@router.post("/logout", status_code=204, response_class=Response, responses={401: {"model": ErrorBody}})
async def logout(request: Request, user: CurrentUser) -> Response:
    """Revoke the token (or web session) this request came with."""
    await sign_out(request.app.state.engine, user)
    response = Response(status_code=204)
    if user.kind == WEB:
        delete_session_cookie(response)
    return response
