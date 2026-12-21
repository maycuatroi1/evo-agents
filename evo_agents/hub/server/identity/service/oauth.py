"""The hub as the OAuth 2.1 authorization server of /mcp: the authorize request, the member's consent, and the code
and refresh grants of the token endpoint (``evo_agents.hub.server.identity.routes.oauth``)."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from collections.abc import Mapping
from urllib.parse import urlencode, urlsplit

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.identity.models.oauth import (
    ACCESS_TTL,
    CODE,
    CODE_PREFIX,
    CONSENT_PAGE,
    CONSENT_PURPOSE,
    CONSENT_WINDOW_SECONDS,
    MAX_SCOPE,
    MAX_STATE,
    OFFLINE_ACCESS,
    REFRESH,
    SCOPES,
    AuthorizeRequest,
    ConsentView,
    OAuthError,
    TokenAnswer,
)
from evo_agents.hub.server.identity.repository import oauth as repository
from evo_agents.hub.server.identity.service import oauth_clients as clients
from evo_agents.hub.server.mcp.run import MOUNT
from evo_agents.hub.server.security import (
    OAUTH,
    REFRESH_PREFIX,
    TOKEN_BYTES,
    Principal,
    b64,
    hash_token,
    new_token,
    sign,
    unsign,
)

log = logging.getLogger("evo_agents.hub.server.identity.routes.oauth")

_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def resource_of(config: HubConfig) -> str:
    return f"{config.public_url}{MOUNT}"


async def authorize(config: HubConfig, query: Mapping[str, str]) -> str:
    client_id = query.get("client_id") or ""
    found = await clients.document(config, client_id)
    redirect_uri = query.get("redirect_uri") or ""
    if not clients.redirect_allowed(redirect_uri, found.redirect_uris):
        raise OAuthError("invalid_request", "redirect_uri is not one of the redirect URIs of the client's document")
    state = query.get("state")
    if state is not None and len(state) > MAX_STATE:
        raise OAuthError("invalid_request", f"state is at most {MAX_STATE} characters")

    def refuse(error: str, description: str) -> OAuthError:
        return OAuthError(error, description, redirect_uri=redirect_uri, state=state)

    if query.get("response_type") != "code":
        raise refuse("unsupported_response_type", "response_type must be code")
    challenge = query.get("code_challenge") or ""
    if query.get("code_challenge_method") != "S256" or not _CHALLENGE.fullmatch(challenge):
        raise refuse("invalid_request", "PKCE is required: code_challenge with code_challenge_method S256")
    if query.get("resource") != resource_of(config):
        raise refuse("invalid_target", f"resource must be {resource_of(config)}")
    scope = query.get("scope")
    if scope is not None and len(scope) > MAX_SCOPE:
        raise refuse("invalid_scope", f"scope is at most {MAX_SCOPE} characters")
    payload = {"c": client_id, "r": redirect_uri, "p": challenge, "s": state, "o": scope}
    signed = sign(config.session_secret, CONSENT_PURPOSE, payload, CONSENT_WINDOW_SECONDS)
    return f"{CONSENT_PAGE}?{urlencode({'request': signed})}"


def pending(config: HubConfig, signed: str) -> AuthorizeRequest:
    payload = unsign(config.session_secret, CONSENT_PURPOSE, signed)
    if payload is None:
        raise OAuthError(
            "invalid_request", "the authorization request is expired or not the hub's: start again in the client"
        )
    return AuthorizeRequest(
        client_id=str(payload["c"]),
        redirect_uri=str(payload["r"]),
        code_challenge=str(payload["p"]),
        resource=resource_of(config),
        state=payload.get("s"),
        scope=payload.get("o"),
    )


async def consent_view(config: HubConfig, user: Principal, signed: str) -> ConsentView:
    request = pending(config, signed)
    found = await clients.document(config, request.client_id)
    return ConsentView(
        client_id=found.client_id,
        client_host=found.host,
        client_name=found.name,
        redirect_uri=request.redirect_uri,
        redirect_host=urlsplit(request.redirect_uri).hostname or "",
        loopback_only=all(clients.loopback(uri) for uri in found.redirect_uris),
        login=user.login,
        sink=config.oauth_sink(found.host) or "",
        resource=request.resource,
    )


async def decide(engine: AsyncEngine, config: HubConfig, user: Principal, signed: str, approve: bool) -> str:
    request = pending(config, signed)
    answer = {"state": request.state} if request.state is not None else {}
    if not approve:
        return _redirect(request.redirect_uri, {"error": "access_denied", **answer, "iss": config.public_url})
    found = await clients.document(config, request.client_id)
    sink = config.oauth_sink(found.host)
    if sink is None or not clients.redirect_allowed(request.redirect_uri, found.redirect_uris):
        raise OAuthError("invalid_client", "this hub no longer trusts the client: start again in the client")
    code = CODE_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
    hash_of_a_token_never_shown = hash_token(new_token(OAUTH))
    async with UnitOfWork(engine) as conn:
        token_id = await repository.insert_grant(
            conn,
            kind=OAUTH,
            row_hash=hash_of_a_token_never_shown,
            user_id=user.user_id,
            host=found.host,
            client_id=found.client_id,
            client_name=found.name,
            sink=sink,
            resource=request.resource,
            redirect_uri=request.redirect_uri,
            code_challenge=request.code_challenge,
            code_hash=hash_token(code),
        )
        target = audit.token_target(token_id)
        await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.OAUTH_GRANT, target=target)
    log.info("oauth grant", extra={"token_id": token_id, "client": found.host, "by": user.login})
    return _redirect(request.redirect_uri, {"code": code, **answer, "iss": config.public_url})


async def exchange(engine: AsyncEngine, config: HubConfig, form: Mapping[str, str]) -> TokenAnswer:
    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        return await _code_grant(engine, config, form)
    if grant_type == "refresh_token":
        return await _refresh_grant(engine, config, form)
    raise OAuthError("unsupported_grant_type", "grant_type must be authorization_code or refresh_token")


async def _code_grant(engine: AsyncEngine, config: HubConfig, form: Mapping[str, str]) -> TokenAnswer:
    code = form.get("code") or ""
    verifier = form.get("code_verifier") or ""
    if not _VERIFIER.fullmatch(verifier):
        raise OAuthError("invalid_request", "code_verifier is required: 43 to 128 characters of RFC 7636")
    async with UnitOfWork(engine) as conn:
        found = await repository.locked_secret(conn, OAUTH, hash_token(code), CODE)
        if found is None:
            refused = OAuthError("invalid_grant", "the code is unknown")
        elif found.spent:
            # RFC 6749 section 4.1.2: a code used twice revokes what it gave
            if await repository.revoke_grant(conn, OAUTH, found.token_id):
                await _audit(conn, found.user_id, found.token_id, audit.OAUTH_CODE_REUSE)
            refused = OAuthError("invalid_grant", "the code was already used: the grant it gave is revoked")
        else:
            await repository.spend(conn, found.secret_id)
            refused = _code_refusal(config, found, form, verifier)
            if refused is None:
                answer = await _issue(conn, found.token_id)
    if refused is not None:
        log.info("oauth code refused", extra={"error": refused.error})
        raise refused
    return answer


def _code_refusal(config, found, form: Mapping[str, str], verifier: str) -> OAuthError | None:
    if found.revoked or found.expired:
        return OAuthError("invalid_grant", "the code is expired or its grant revoked")
    if form.get("client_id") != found.client_id:
        return OAuthError("invalid_grant", "the code was given to another client")
    if form.get("redirect_uri") != found.redirect_uri:
        return OAuthError("invalid_grant", "redirect_uri is not the one of the authorization request")
    if b64(hashlib.sha256(verifier.encode()).digest()) != found.code_challenge:
        return OAuthError("invalid_grant", "code_verifier does not match the code_challenge")
    resource = form.get("resource")
    if resource is not None and resource != found.resource:
        return OAuthError("invalid_target", f"resource must be {resource_of(config)}")
    return None


async def _refresh_grant(engine: AsyncEngine, config: HubConfig, form: Mapping[str, str]) -> TokenAnswer:
    refresh = form.get("refresh_token") or ""
    async with UnitOfWork(engine) as conn:
        found = await repository.locked_secret(conn, OAUTH, hash_token(refresh), REFRESH)
        if found is None:
            refused = OAuthError("invalid_grant", "the refresh token is unknown")
        elif found.spent:
            # a rotated refresh token coming back means it leaked: end the whole grant
            if await repository.revoke_grant(conn, OAUTH, found.token_id):
                await _audit(conn, found.user_id, found.token_id, audit.OAUTH_REFRESH_REUSE)
            refused = OAuthError("invalid_grant", "the refresh token was already used: the grant is revoked")
        elif found.revoked or found.expired:
            refused = OAuthError("invalid_grant", "the refresh token is expired or its grant revoked")
        elif form.get("client_id") != found.client_id:
            refused = OAuthError("invalid_grant", "the refresh token was given to another client")
        elif form.get("resource") not in (None, found.resource):
            refused = OAuthError("invalid_target", f"resource must be {resource_of(config)}")
        else:
            refused = None
            await repository.spend(conn, found.secret_id)
            answer = await _issue(conn, found.token_id)
    if refused is not None:
        log.info("oauth refresh refused", extra={"error": refused.error})
        raise refused
    return answer


async def _issue(conn, token_id: int) -> TokenAnswer:
    access, refresh = new_token(OAUTH), REFRESH_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
    await repository.issue_pair(conn, token_id, hash_token(access), hash_token(refresh))
    return TokenAnswer(
        access_token=access,
        expires_in=int(ACCESS_TTL.total_seconds()),
        refresh_token=refresh,
        scope=" ".join((*SCOPES, OFFLINE_ACCESS)),
    )


async def _audit(conn, user_id: int, token_id: int, action: str) -> None:
    await audit.record(conn, actor_id=user_id, token_id=token_id, action=action, target=audit.token_target(token_id))


def _redirect(redirect_uri: str, params: dict) -> str:
    joiner = "&" if urlsplit(redirect_uri).query else "?"
    return redirect_uri + joiner + urlencode(params)


def redirect_error(config: HubConfig, error: OAuthError) -> str:
    assert error.redirect_uri is not None
    params = {"error": error.error, "error_description": error.description}
    if error.state is not None:
        params["state"] = error.state
    return _redirect(error.redirect_uri, {**params, "iss": config.public_url})
