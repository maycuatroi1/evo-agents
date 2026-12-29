"""McpGate: checks path, host, origin, token, run and session headers of every /mcp request before the SDK."""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urlsplit

import psycopg
from fastapi import HTTPException
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, TransportSecuritySettings
from sqlalchemy import exc as sa_exc
from starlette.requests import Request

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.mcp.tools import LOCAL_RUN_HEADER, PROJECT_HEADER, RUN_HEADER, SINK_HEADER
from evo_agents.hub.memory.core import AGENT_SINK
from evo_agents.hub.server.base.models import PROJECT_NAME
from evo_agents.hub.server.errors import error_response
from evo_agents.hub.server.identity.models.oauth import PROTECTED_RESOURCE_PATH
from evo_agents.hub.server.mcp.run import MOUNT, run_principal
from evo_agents.hub.server.security import (
    JOIN_HINT,
    LOGIN_HINT,
    MACHINE,
    OAUTH,
    PREFIXES,
    WORKER,
    WWW_AUTHENTICATE,
    authenticate,
)

log = logging.getLogger(__name__)

ENDPOINT = MOUNT + "/"
MAX_BODY = DEFAULT_MAX_REQUEST_BODY_SIZE
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
EVERY_INTERFACE = ("0.0.0.0", "::", "")
SESSION = "evo_mcp"
_PROJECT = re.compile(PROJECT_NAME)
_SINK = re.compile(r"[^\x00-\x1f\x7f]{1,100}")
_RUN = re.compile(r"[1-9][0-9]{0,17}")
RUN_ONLY = (
    f"a worker token opens {MOUNT} only for the agent of a run its worker holds, named in {RUN_HEADER}: "
    "`evo-agents hub mcp` sends it inside a run"
)


@dataclass(frozen=True)
class McpSession:
    project: str | None
    sink: str
    local_run: int | None = None
    oauth: bool = False


CURRENT: ContextVar[McpSession | None] = ContextVar("evo_mcp_session", default=None)


def transport_security(config: HubConfig) -> TransportSecuritySettings:
    hosts, origins = [], []
    for name in LOOPBACK:
        hosts += [name, f"{name}:*"]
        origins += [f"{scheme}://{name}{port}" for scheme in ("http", "https") for port in ("", ":*")]
    if config.public_url:
        parts = urlsplit(config.public_url)
        hostname = parts.hostname or ""
        name = f"[{hostname}]" if ":" in hostname else hostname
        default = 443 if parts.scheme == "https" else 80
        hosts += [name if parts.port is None else f"{name}:{parts.port}", f"{name}:{parts.port or default}"]
        origins.append(f"{parts.scheme}://{name}" + ("" if parts.port is None else f":{parts.port}"))
    if config.host not in EVERY_INTERFACE:
        name = f"[{config.host}]" if ":" in config.host else config.host
        hosts += [name, f"{name}:{config.port}"]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(dict.fromkeys(hosts)),
        allowed_origins=list(dict.fromkeys(origins)),
    )


def allowed(value: str, patterns: list[str]) -> bool:
    return any(value == pattern or (pattern.endswith(":*") and value.startswith(pattern[:-1])) for pattern in patterns)


class McpGate:
    def __init__(self, app, security: TransportSecuritySettings):
        self.app = app
        self.security = security

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not (path == MOUNT or path.startswith(ENDPOINT)):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        refusal = await self._check(request)
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        headers = scope["headers"]
        if self._client_origin(request):
            # the SDK checks Origin again against the hub's own pages: a Claude surface already passed _check
            headers = [(key, value) for key, value in headers if key != b"origin"]
        # a copy: the access line of RequestContext keeps the path as sent; the state, and so the caller, is shared
        moved = {**scope, "path": ENDPOINT, "raw_path": ENDPOINT.encode(), "headers": headers}
        held = CURRENT.set(getattr(request.state, SESSION))
        try:
            await self.app(moved, receive, send)
        finally:
            CURRENT.reset(held)

    def _client_origin(self, request: Request) -> bool:
        origin = request.headers.get("origin")
        if origin is None or allowed(origin, self.security.allowed_origins):
            return False
        parts = urlsplit(origin)
        if parts.scheme != "https" or parts.hostname is None or parts.port is not None or parts.path:
            return False
        return request.app.state.config.oauth_sink(parts.hostname) is not None

    async def _check(self, request: Request):
        host = request.headers.get("host", "")
        if not allowed(host, self.security.allowed_hosts):
            log.warning("mcp request refused: host not allowed", extra={"host": host[:255]})
            return error_response(
                request, 421, "this hub does not answer MCP for that host: use the URL in EVO_HUB_PUBLIC_URL"
            )
        origin = request.headers.get("origin")
        if (
            origin is not None
            and not allowed(origin, self.security.allowed_origins)
            and not self._client_origin(request)
        ):
            log.warning("mcp request refused: origin not allowed", extra={"origin": origin[:255]})
            return error_response(request, 403, "MCP is not answered for pages of another origin")
        if request.scope["path"] not in (MOUNT, ENDPOINT):
            return error_response(request, 404, f"MCP is answered at {MOUNT} only")
        if request.method != "POST":
            return error_response(
                request,
                405,
                f"{MOUNT} takes POST: every message gets its answer as JSON, and no stream is kept open",
                headers={"Allow": "POST"},
            )
        refusal = await self._authenticate(request)
        if refusal is not None:
            return refusal
        project = request.headers.get(PROJECT_HEADER) or None
        if project is not None and not _PROJECT.fullmatch(project):
            return error_response(request, 400, f"{PROJECT_HEADER} must be the name of a project on the hub")
        scope = request.state.principal.scope
        if scope is not None:
            if project is not None and project != scope.project:
                message = (
                    f"run {scope.run_id} is of project {scope.project}: its agent cannot open a session of {project}"
                )
                return error_response(request, 403, message)
            project = scope.project
        sink = request.state.principal.sink or request.headers.get(SINK_HEADER) or AGENT_SINK
        if not _SINK.fullmatch(sink):
            message = f"{SINK_HEADER} must name a sink: printable text, 100 characters at most"
            return error_response(request, 400, message)
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
            return error_response(request, 413, f"an MCP message is at most {MAX_BODY // (1024 * 1024)} MiB")
        local = request.headers.get(LOCAL_RUN_HEADER)
        local_run = int(local) if local is not None and _RUN.fullmatch(local) and scope is None else None
        oauth = request.state.principal.kind == OAUTH and scope is None
        setattr(request.state, SESSION, McpSession(project, sink, local_run, oauth))
        return None

    @staticmethod
    async def _authenticate(request: Request):
        authorization = request.headers.get("authorization")
        if authorization is None:
            message = (
                f"MCP needs a machine token or an OAuth access token as `Authorization: Bearer <token>`: {LOGIN_HINT}"
            )
            return _unauthorized(request, message)
        scheme, _, token = authorization.strip().partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return _unauthorized(request, f"the Authorization header must be `Bearer <token>`: {LOGIN_HINT}")
        token = token.strip()
        kind = next((each for each in (WORKER, OAUTH) if token.startswith(PREFIXES[each])), MACHINE)
        run = request.headers.get(RUN_HEADER)
        if kind == WORKER and run is None:
            return error_response(request, 403, RUN_ONLY)
        if kind != WORKER and run is not None:
            return error_response(request, 400, f"{RUN_HEADER} goes with a worker token: a machine token is no run's")
        if run is not None and not _RUN.fullmatch(run):
            return error_response(request, 400, f"{RUN_HEADER} must be the id of a run")
        run_id = None if run is None else int(run)
        config, engine = request.app.state.config, request.app.state.engine
        try:
            principal = await authenticate(engine, token, kind, config)
            if principal is not None and run_id is not None:
                async with engine.begin() as conn:
                    principal = await run_principal(conn, principal, run_id)
        except (psycopg.OperationalError, sa_exc.OperationalError) as exc:
            log.warning("cannot check a credential: database unavailable", extra={"error": type(exc).__name__})
            return error_response(request, 503, "the hub database is unavailable; try again shortly")
        except HTTPException as exc:
            log.warning("mcp request refused: run not held", extra={"run_id": run_id, "reason": http_detail(exc)})
            return error_response(request, exc.status_code, http_detail(exc))
        if principal is None:
            hint = JOIN_HINT if kind == WORKER else LOGIN_HINT
            what = {WORKER: "worker token", OAUTH: "OAuth access token"}.get(kind, "token")
            return _unauthorized(request, f"the {what} is revoked, expired or unknown: {hint}", rejected=True)
        request.state.principal = principal
        return None


def _unauthorized(request: Request, message: str, *, rejected: bool = False):
    public_url = request.app.state.config.public_url
    if public_url is None:
        return error_response(request, 401, message, headers=WWW_AUTHENTICATE)
    error = 'error="invalid_token", ' if rejected else ""
    metadata = public_url + PROTECTED_RESOURCE_PATH + MOUNT
    challenge = f'{WWW_AUTHENTICATE["WWW-Authenticate"]}, {error}resource_metadata="{metadata}"'
    return error_response(request, 401, message, headers={"WWW-Authenticate": challenge})


def http_detail(exc: HTTPException) -> str:
    return exc.detail if isinstance(exc.detail, str) else f"the hub refused the call (HTTP {exc.status_code})"
