"""The hub as the OAuth 2.1 authorization server of /mcp: discovery, authorize, consent and token."""

from __future__ import annotations

import logging
from typing import Annotated
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.identity.models.oauth import (
    AUTHORIZATION_SERVER_PATH,
    AUTHORIZE_PATH,
    MAX_FORM_BYTES,
    MAX_URL,
    OFFLINE_ACCESS,
    PROTECTED_RESOURCE_PATH,
    SCOPES,
    TOKEN_PATH,
    AuthorizationServer,
    ConsentAnswer,
    ConsentDecision,
    ConsentView,
    OAuthError,
    ProtectedResource,
    TokenAnswer,
    TokenErrorBody,
)
from evo_agents.hub.server.identity.routes.web_auth import WebConfig
from evo_agents.hub.server.identity.service import oauth as service
from evo_agents.hub.server.mcp.run import MOUNT
from evo_agents.hub.server.security import SESSION_COOKIE, WEB, CurrentUser, Principal, authenticate

log = logging.getLogger(__name__)

FORM = "application/x-www-form-urlencoded"
LOGIN = "/v1/auth/web/login"
OAUTH_ERROR = {400: {"model": TokenErrorBody, "description": "an RFC 6749 error"}}

well_known = APIRouter(
    tags=["oauth"], responses={404: {"model": ErrorBody, "description": "EVO_HUB_PUBLIC_URL is not set"}}
)
router = APIRouter(prefix="/v1/oauth", tags=["oauth"])


def issuer(request: Request) -> HubConfig:
    config: HubConfig = request.app.state.config
    if config.public_url is None:
        raise HTTPException(404, "this hub has no EVO_HUB_PUBLIC_URL, so it is no OAuth authorization server")
    return config


Issuer = Annotated[HubConfig, Depends(issuer)]


def _protected_resource(config: HubConfig) -> ProtectedResource:
    return ProtectedResource(
        resource=service.resource_of(config),
        authorization_servers=[config.public_url],
        bearer_methods_supported=["header"],
        scopes_supported=list(SCOPES),
        resource_name="evo-agents hub",
    )


@well_known.get(PROTECTED_RESOURCE_PATH + MOUNT, response_model=ProtectedResource)
async def protected_resource_of_mcp(config: Issuer) -> ProtectedResource:
    """RFC 9728 metadata of /mcp: the resource and the authorization server that issues its tokens."""
    return _protected_resource(config)


@well_known.get(PROTECTED_RESOURCE_PATH, response_model=ProtectedResource)
async def protected_resource(config: Issuer) -> ProtectedResource:
    """RFC 9728 metadata at the root, for clients that probe there after the path of /mcp."""
    return _protected_resource(config)


@well_known.get(AUTHORIZATION_SERVER_PATH, response_model=AuthorizationServer)
async def authorization_server(config: Issuer) -> AuthorizationServer:
    """RFC 8414 metadata of the hub as authorization server: Client ID Metadata Documents, PKCE S256, no secrets."""
    return AuthorizationServer(
        issuer=config.public_url,
        authorization_endpoint=config.public_url + AUTHORIZE_PATH,
        token_endpoint=config.public_url + TOKEN_PATH,
        response_types_supported=["code"],
        grant_types_supported=["authorization_code", "refresh_token"],
        token_endpoint_auth_methods_supported=["none"],
        code_challenge_methods_supported=["S256"],
        scopes_supported=[*SCOPES, OFFLINE_ACCESS],
        client_id_metadata_document_supported=True,
        authorization_response_iss_parameter_supported=True,
    )


def _oauth_error(error: OAuthError) -> JSONResponse:
    body = TokenErrorBody(error=error.error, error_description=error.description)
    return JSONResponse(body.model_dump(), status_code=400, headers=NO_STORE)


@router.get("/authorize", status_code=302, response_class=RedirectResponse, responses=OAUTH_ERROR)
async def authorize(
    request: Request,
    config: WebConfig,
    client_id: Annotated[
        str | None, Query(max_length=MAX_URL, description="the https URL of the client's metadata document")
    ] = None,
    redirect_uri: Annotated[str | None, Query(max_length=MAX_URL)] = None,
    response_type: Annotated[str | None, Query(max_length=32)] = None,
    code_challenge: Annotated[str | None, Query(max_length=128)] = None,
    code_challenge_method: Annotated[str | None, Query(max_length=16)] = None,
    resource: Annotated[str | None, Query(max_length=MAX_URL, description="RFC 8707: the URL of /mcp")] = None,
    state: Annotated[str | None, Query(max_length=1024)] = None,
    scope: Annotated[str | None, Query(max_length=1024)] = None,
):
    """Check the client's request, then send the browser to sign in if needed and to the consent page."""
    query = {
        name: value
        for name, value in {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": response_type,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "resource": resource,
            "state": state,
            "scope": scope,
        }.items()
        if value is not None
    }
    try:
        consent = await service.authorize(config, query)
    except OAuthError as exc:
        log.info("oauth authorize refused", extra={"error": exc.error})
        if exc.redirect_uri is None:
            return _oauth_error(exc)
        return RedirectResponse(service.redirect_error(config, exc), status_code=302, headers=NO_STORE)
    cookie = request.cookies.get(SESSION_COOKIE)
    signed_in = cookie is not None and await authenticate(request.app.state.engine, cookie, WEB, config) is not None
    location = consent if signed_in else f"{LOGIN}?{urlencode({'next': consent})}"
    return RedirectResponse(location, status_code=302, headers=NO_STORE)


def _web_member(user: Principal) -> Principal:
    if user.kind != WEB:
        raise HTTPException(403, "a member consents in the hub's web page, signed in with GitHub")
    return user


@router.get("/consent", response_model=ConsentView, responses={**OAUTH_ERROR, 403: {"model": ErrorBody}})
async def consent_view(
    config: WebConfig,
    user: CurrentUser,
    request: Annotated[str, Query(max_length=4096, description="the signed request the authorize step gave")],
):
    """What the consent page shows: the client by the host of its client_id, where it returns, and the member and sink
    the grant would act as."""
    try:
        view = await service.consent_view(config, _web_member(user), request)
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(view.model_dump(), headers=NO_STORE)


@router.post("/consent", response_model=ConsentAnswer, responses={**OAUTH_ERROR, 403: {"model": ErrorBody}})
async def consent(request: Request, config: WebConfig, user: CurrentUser, decision: ConsentDecision):
    """Approve or deny the client's request; approving stores a grant of the member to the client and gives it a code."""
    try:
        location = await service.decide(
            request.app.state.engine, config, _web_member(user), decision.request, decision.approve
        )
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(ConsentAnswer(redirect_to=location).model_dump(), headers=NO_STORE)


TOKEN_FORM = {
    "requestBody": {
        "required": True,
        "content": {
            FORM: {
                "schema": {
                    "type": "object",
                    "required": ["grant_type", "client_id"],
                    "properties": {
                        name: {"type": "string"}
                        for name in (
                            "grant_type",
                            "client_id",
                            "code",
                            "redirect_uri",
                            "code_verifier",
                            "refresh_token",
                            "resource",
                            "scope",
                        )
                    },
                }
            }
        },
    }
}


@router.post("/token", response_model=TokenAnswer, responses=OAUTH_ERROR, openapi_extra=TOKEN_FORM)
async def token(request: Request, config: Issuer):
    """Exchange a code (with its PKCE verifier) or a refresh token for an access token and a new refresh token."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != FORM:
        return _oauth_error(OAuthError("invalid_request", f"the token request is {FORM}"))
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_FORM_BYTES):
        return _oauth_error(OAuthError("invalid_request", f"the token request is at most {MAX_FORM_BYTES} bytes"))
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        return _oauth_error(OAuthError("invalid_request", f"the token request is at most {MAX_FORM_BYTES} bytes"))
    try:
        pairs = parse_qsl(body.decode("ascii"), keep_blank_values=False, strict_parsing=False, max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        return _oauth_error(OAuthError("invalid_request", "the token request is not a valid form"))
    form: dict[str, str] = {}
    for name, value in pairs:
        if name in form:
            return _oauth_error(OAuthError("invalid_request", f"{name} is given twice"))
        form[name] = value
    try:
        answer = await service.exchange(request.app.state.engine, config, form)
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(answer.model_dump(), headers={**NO_STORE, "Pragma": "no-cache"})
