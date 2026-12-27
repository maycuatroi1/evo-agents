"""Hub credentials and the check every /v1 request goes through."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated

import psycopg
from fastapi import Depends, HTTPException, Request
from sqlalchemy import Text, and_, any_, bindparam, case, exists, func, insert, literal, or_, select, update
from sqlalchemy import exc as sa_exc
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.responses import Response
from starlette.websockets import WebSocketClose

from evo_agents.hub import cache
from evo_agents.hub.access import ROLES, has_role
from evo_agents.hub.db import engine_for
from evo_agents.hub.runs.core import HELD_STATES, PROTOCOL_HEADER, PROTOCOL_VERSION
from evo_agents.hub.server.errors import error_response
from evo_agents.hub.server.kg.repository import run_access as kg_run_access
from evo_agents.hub.server.runs.service import access_rules as run_access_rules
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

MACHINE = "machine"
WEB = "web"
WORKER = "worker"
RUN = "run"
APP = "app"
OAUTH = "oauth"
PREFIXES = {MACHINE: "evh_", WEB: "evs_", WORKER: "evw_", RUN: "evr_", APP: "eva_", OAUTH: "evc_"}
REFRESH_PREFIX = "evn_"
STORED_KIND = {APP: WEB}
TOKEN_BYTES = 32
TOKEN_TTL = timedelta(days=90)
TOUCH_EVERY = timedelta(days=1)
SESSION_COOKIE = "evo_hub_session"
CSRF_HEADER = "X-Evo-CSRF"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PROTECTED_PREFIX = "/v1/"
WORKER_PREFIX = "/v1/worker/"
PUBLIC_PATHS = frozenset(
    {
        "/v1/health",
        "/v1/health/live",
        "/v1/health/ready",
        "/v1/openapi.json",
        "/v1/auth/config",
        "/v1/auth/github",
        "/v1/auth/web/login",
        "/v1/auth/web/callback",
        "/v1/auth/app-session",
        "/v1/oauth/authorize",
        "/v1/oauth/token",
        "/v1/worker/join",
        "/v1/invites/preview",
        # Telegram's webhook secret is the credential; the one core plugin hook kept outside HOOKS_PREFIX.
        "/v1/telegram/webhook",
        "/v1/branding",
        "/v1/branding/logo",
        "/v1/branding/favicon",
        "/v1/push/config",
        "/v1/messages",
        "/v1/chat/completions",
        "/v1/responses",
        "/v1/models",
    }
)
HOOKS_PREFIX = "/v1/hooks/"
CORE_HOOKS = frozenset({"cron"})
SELLER_PREFIX = "/v1/seller-api/"
# Paths under these prefixes check their own credential (a ticket, a plugin token, a hook secret, an order's secret).
PUBLIC_PREFIXES = ("/v1/plugin-ui/", "/v1/plugin-api/", HOOKS_PREFIX, SELLER_PREFIX)
# The random token in these public paths is the credential, and what the path gives is public anyway.
PUBLIC_ROUTES = (re.compile(r"/v1/secret-transfers/[A-Za-z0-9_-]{32}/key"),)
# Every other websocket under /v1 is closed before the app sees it.
SELF_CHECKED_WEBSOCKETS = (
    re.compile(r"/v1/projects/[^/]+/runs/[^/]+/terminal"),
    re.compile(r"/v1/worker/runs/[^/]+/terminal"),
    re.compile(r"/v1/projects/[^/]+/runs/[^/]+/browser"),
    re.compile(r"/v1/worker/runs/[^/]+/browser"),
)
WEBSOCKET_REFUSED = 4403
INGEST_PREFIX = "evi_"
INGEST_ROUTE = re.compile(r"/v1/signals/[^/]+")
LOGIN_HINT = "run `evo-agents hub login`"
JOIN_HINT = "join the machine with `evo-agents worker join`"
WWW_AUTHENTICATE = {"WWW-Authenticate": 'Bearer realm="evo-agents hub"'}

_TOKEN = re.compile(r"ev[hswrac]_[A-Za-z0-9_-]{43}")


def holds(role: str | None, needed: str) -> bool:
    return has_role(role, needed)


WRITER_ROLES = tuple(role for role in ROLES if holds(role, "writer"))


def admin_login(users=None):
    users = tables.users if users is None else users
    bound = tables.users.alias("bound")
    own = func.lower(users.c.login)
    taken = exists().where(bound.c.admin_login == own)
    return func.coalesce(users.c.admin_login, case((taken, None), else_=own))


def admin_granted(users=None):
    users = tables.users if users is None else users
    return users.c.admin_granted_at.is_not(None)


def is_hub_admin(config, admin_as: str | None, granted) -> bool:
    return bool(granted) or (config is not None and config.is_admin(admin_as))


def hub_admins(users, admins: frozenset[str]):
    logins = literal(sorted(admins), ARRAY(Text))
    return or_(admin_login(users) == any_(logins), admin_granted(users))


async def admin_of(conn: AsyncConnection, config, user_id: int) -> bool:
    users = tables.users
    query = select(admin_login(users), admin_granted(users)).where(users.c.id == user_id)
    row = (await conn.execute(query)).one_or_none()
    return row is not None and is_hub_admin(config, *row)


async def bind_admin(conn: AsyncConnection, admins: frozenset[str], user_id: int, login: str) -> str | None:
    users = tables.users
    listed = login.lower()
    if listed in admins:
        held = select(users.c.admin_login).where(users.c.id == user_id).with_for_update()
        if (await conn.execute(held)).scalar_one_or_none() not in admins:
            bound = tables.users.alias("bound")
            free = ~exists().where(bound.c.admin_login == listed)
            try:
                async with conn.begin_nested():
                    await conn.execute(update(users).values(admin_login=listed).where(users.c.id == user_id, free))
            except sa_exc.IntegrityError:  # another account bound it at the same moment: it is that one's
                pass
    return (await conn.execute(select(admin_login()).where(users.c.id == user_id))).scalar_one_or_none()


async def member_principal(conn: AsyncConnection, user_id: int, config) -> Principal:
    users = tables.users
    granted = admin_granted(users).label("admin_granted")
    query = select(users.c.login, admin_login(users).label("admin_login"), granted).where(users.c.id == user_id)
    row = (await conn.execute(query)).one()
    admin = is_hub_admin(config, row.admin_login, row.admin_granted)
    return Principal(
        user_id, row.login, admin, None, MACHINE, "", admin_login=row.admin_login, admin_granted=row.admin_granted
    )


async def bind_admins(engine, admins: frozenset[str]) -> None:
    users = tables.users
    query = select(users.c.id, users.c.login).where(
        func.lower(users.c.login).in_(sorted(admins)), users.c.github_id.is_not(None)
    )
    async with engine.begin() as conn:
        for row in (await conn.execute(query)).all():
            await bind_admin(conn, admins, row.id, row.login)


def _authenticate():
    tokens, users = tables.tokens, tables.users
    found = (
        select(
            tokens.c.id,
            tokens.c.user_id,
            users.c.login,
            admin_login(users).label("admin_login"),
            admin_granted(users).label("admin_granted"),
        )
        .join_from(tokens, users, users.c.id == tokens.c.user_id)
        .where(
            tokens.c.token_hash == bindparam("digest"),
            tokens.c.kind == bindparam("token_kind"),
            tokens.c.revoked_at.is_(None),
            tokens.c.expires_at > func.now(),
        )
        .cte("found")
    )
    touched = (
        update(tokens)
        .values(last_used_at=func.now(), expires_at=func.now() + TOKEN_TTL)
        .where(
            tokens.c.id == select(found.c.id).scalar_subquery(),
            or_(tokens.c.last_used_at.is_(None), tokens.c.last_used_at <= func.now() - TOUCH_EVERY),
        )
        .returning(tokens.c.id)
        .cte("touched")
    )
    seen = (
        update(users)
        .values(last_seen_at=func.now())
        .where(users.c.id == select(found.c.user_id).scalar_subquery(), exists(select(touched.c.id)))
        .returning(users.c.id)
        .cte("seen")
    )
    columns = (found.c.id, found.c.user_id, found.c.login, found.c.admin_login, found.c.admin_granted)
    return select(*columns).add_cte(touched, seen)


AUTHENTICATE = _authenticate()


def _authenticate_oauth():
    tokens, users, grants, secrets_ = tables.tokens, tables.users, tables.oauth_grants, tables.oauth_secrets
    found = (
        select(
            tokens.c.id,
            tokens.c.user_id,
            users.c.login,
            admin_login(users).label("admin_login"),
            admin_granted(users).label("admin_granted"),
            grants.c.sink,
        )
        .join_from(secrets_, tokens, tokens.c.id == secrets_.c.token_id)
        .join(grants, grants.c.token_id == tokens.c.id)
        .join(users, users.c.id == tokens.c.user_id)
        .where(
            secrets_.c.token_hash == bindparam("digest"),
            secrets_.c.use == "access",
            secrets_.c.spent_at.is_(None),
            secrets_.c.expires_at > func.now(),
            tokens.c.kind == OAUTH,
            tokens.c.revoked_at.is_(None),
            tokens.c.expires_at > func.now(),
        )
        .cte("found")
    )
    touched = (
        update(tokens)
        .values(last_used_at=func.now())
        .where(
            tokens.c.id == select(found.c.id).scalar_subquery(),
            or_(tokens.c.last_used_at.is_(None), tokens.c.last_used_at <= func.now() - TOUCH_EVERY),
        )
        .returning(tokens.c.id)
        .cte("touched")
    )
    columns = (found.c.id, found.c.user_id, found.c.login, found.c.admin_login, found.c.admin_granted, found.c.sink)
    return select(*columns).add_cte(touched)


AUTHENTICATE_OAUTH = _authenticate_oauth()


def _live_run_token(match):
    tokens, users, cl, r, w, g, p = (
        tables.tokens,
        tables.users,
        tables.credential_leases,
        tables.runs,
        tables.workers,
        tables.grants,
        tables.projects,
    )
    kg = tokens.c.host == kg_run_access.host_of(r.c.id)
    return (
        select(
            tokens.c.id,
            tokens.c.user_id,
            users.c.login,
            admin_login(users).label("admin_login"),
            cl.c.run_id,
            users.c.run_reach,
            kg.label("kg"),
            p.c.name.label("project"),
            admin_granted(users).label("admin_granted"),
        )
        .join_from(tokens, users, users.c.id == tokens.c.user_id)
        .join(cl, cl.c.token_id == tokens.c.id)
        .join(r, r.c.id == cl.c.run_id)
        .join(p, p.c.id == r.c.project_id)
        .join(w, w.c.id == cl.c.worker_id)
        .join(g, and_(g.c.project_id == r.c.project_id, g.c.user_id == tokens.c.user_id))
        .where(
            match,
            tokens.c.kind == RUN,
            tokens.c.revoked_at.is_(None),
            tokens.c.expires_at > func.now(),
            cl.c.revoked_at.is_(None),
            or_(r.c.as_owner.is_(True), kg),
            r.c.state.in_(HELD_STATES),
            r.c.worker_id == cl.c.worker_id,
            r.c.dispatched_by == tokens.c.user_id,
            w.c.revoked_at.is_(None),
            g.c.role.in_(WRITER_ROLES),
        )
    )


def _authenticate_run():
    tokens = tables.tokens
    found = _live_run_token(tokens.c.token_hash == bindparam("digest")).cte("found")
    touched = (
        update(tokens)
        .values(last_used_at=func.now(), expires_at=func.now() + TOKEN_TTL)
        .where(
            tokens.c.id == select(found.c.id).scalar_subquery(),
            or_(tokens.c.last_used_at.is_(None), tokens.c.last_used_at <= func.now() - TOUCH_EVERY),
        )
        .returning(tokens.c.id)
        .cte("touched")
    )
    columns = (
        found.c.id,
        found.c.user_id,
        found.c.login,
        found.c.admin_login,
        found.c.run_id,
        found.c.run_reach,
        found.c.kg,
        found.c.project,
        found.c.admin_granted,
    )
    return select(*columns).add_cte(touched)


AUTHENTICATE_RUN = _authenticate_run()
RUN_TOKEN_LIVE = _live_run_token(tables.tokens.c.id == bindparam("token_id")).with_only_columns(tables.tokens.c.id)

# A write to a column AUTHENTICATE reads drops held credentials on commit, so a revoke stops the next request.
AREA_CREDENTIAL, AREA_RUN_CREDENTIAL = "credential", "run_credential"
HELD_TTL = 10.0
TOKEN_COLUMNS = tuple(tables.tokens.c[name] for name in ("id", "user_id", "kind", "token_hash", "host", "revoked_at"))
USER_COLUMNS = tuple(tables.users.c[name] for name in ("id", "login", "admin_login", "admin_granted_at", "run_reach"))
for _area in (AREA_CREDENTIAL, AREA_RUN_CREDENTIAL):
    cache.watch(_area, *TOKEN_COLUMNS, inserts=False)
    cache.watch(_area, *USER_COLUMNS)
cache.watch(
    AREA_RUN_CREDENTIAL,
    *(tables.credential_leases.c[name] for name in ("id", "token_id", "run_id", "worker_id", "revoked_at")),
    *(tables.runs.c[name] for name in ("id", "state", "as_owner", "worker_id", "dispatched_by", "project_id")),
    tables.workers.c.id,
    tables.workers.c.revoked_at,
    tables.projects.c.id,
    tables.projects.c.name,
    inserts=False,
)
cache.watch(AREA_RUN_CREDENTIAL, tables.grants)


class _NotLive(Exception):
    pass


@dataclass(frozen=True)
class RunScope:
    run_id: int
    project: str
    role: str
    max_level: str
    kind: str = "step"
    profile_id: int | None = None
    profile_version: int | None = None
    agent: str | None = None
    hop: int | None = None
    chat_id: int | None = None
    chat_message_id: int | None = None

    @property
    def namespace(self) -> int | None:
        return self.profile_id if self.agent is not None else None


@dataclass(frozen=True)
class Principal:
    user_id: int
    login: str
    admin: bool
    token_id: int
    kind: str
    token_hash: str
    scope: RunScope | None = None
    run_id: int | None = None
    run_reach: frozenset[str] = frozenset()
    admin_login: str | None = None
    kg_project: str | None = None
    admin_granted: bool = False
    app_session: bool = False
    sink: str | None = None

    def __repr__(self) -> str:
        run = self.scope.run_id if self.scope is not None else self.run_id
        shown = "" if run is None else f", run={run}"
        return f"Principal(login={self.login!r}, token_id={self.token_id}, kind={self.kind!r}{shown})"

    @property
    def acts_for_run(self) -> int | None:
        if self.scope is not None:
            return self.scope.run_id
        return self.run_id if self.kind == RUN else None

    @property
    def run_project(self) -> str | None:
        return self.kg_project if self.scope is None else self.scope.project

    def reaches(self, project: str) -> bool:
        return self.run_project is None or self.run_project == project


@dataclass(frozen=True)
class Issued:
    token: str
    token_id: int
    expires_at: datetime

    def __repr__(self) -> str:
        return f"Issued(token_id={self.token_id})"


def new_token(kind: str) -> str:
    return PREFIXES[kind] + secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(secret: str, purpose: str, message: bytes) -> bytes:
    # The purpose keeps a value signed for one use from being accepted for another.
    return hmac.new(secret.encode(), purpose.encode() + b"\0" + message, hashlib.sha256).digest()


def keyed_digest(secret: str, purpose: str, text: str) -> str:
    return _mac(secret, purpose, text.encode()).hex()


def sign(secret: str, purpose: str, payload: dict, ttl: int) -> str:
    body = b64(json.dumps({**payload, "exp": int(time.time()) + ttl}, separators=(",", ":")).encode())
    return f"{body}.{b64(_mac(secret, purpose, body.encode()))}"


def unsign(secret: str, purpose: str, value: str) -> dict | None:
    body, dot, mac = value.partition(".")
    if not dot or not same(mac, b64(_mac(secret, purpose, body.encode()))):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("exp"), int) or payload["exp"] < time.time():
        return None
    return payload


def csrf_token(secret: str, session_hash: str) -> str:
    return b64(_mac(secret, "csrf", session_hash.encode()))


def set_session_cookie(response: Response, token: str) -> None:
    max_age = int(TOKEN_TTL.total_seconds())
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, path="/", secure=True, httponly=True, samesite="lax")


def delete_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


async def issue_token(conn: AsyncConnection, user_id: int, kind: str, host: str | None) -> Issued:
    token = new_token(kind)
    tokens = tables.tokens
    inserted = await conn.execute(
        insert(tokens)
        .values(
            user_id=user_id,
            kind=STORED_KIND.get(kind, kind),
            token_hash=hash_token(token),
            host=host,
            expires_at=func.now() + TOKEN_TTL,
        )
        .returning(tokens.c.id, tokens.c.expires_at)
    )
    token_id, expires_at = inserted.one()
    return Issued(token, token_id, expires_at)


async def revoke_token(conn: AsyncConnection, token_id: int, user_id: int) -> bool:
    tokens = tables.tokens
    revoked = await conn.execute(
        update(tokens)
        .values(revoked_at=func.now())
        .where(tokens.c.id == token_id, tokens.c.user_id == user_id, tokens.c.revoked_at.is_(None))
        .returning(tokens.c.id)
    )
    return revoked.one_or_none() is not None


async def authenticate(engine, token: str, kind: str, config, held: cache.Cache | None = None) -> Principal | None:
    if not _TOKEN.fullmatch(token) or not token.startswith(PREFIXES[kind]):
        return None
    digest = hash_token(token)

    async def load():
        async with engine.begin() as conn:
            if kind == RUN:
                found = (await conn.execute(AUTHENTICATE_RUN, {"digest": digest})).one_or_none()
            elif kind == OAUTH:
                found = (await conn.execute(AUTHENTICATE_OAUTH, {"digest": digest})).one_or_none()
            else:
                stored = STORED_KIND.get(kind, kind)
                found = (await conn.execute(AUTHENTICATE, {"digest": digest, "token_kind": stored})).one_or_none()
        if found is None:
            raise _NotLive
        return tuple(found)

    try:
        if held is None:
            row = await load()
        else:
            area = AREA_RUN_CREDENTIAL if kind == RUN else AREA_CREDENTIAL
            row = await held.fetch(cache.HUB, f"{area}:{kind}:{digest}", HELD_TTL, load)
    except _NotLive:
        return None
    # the grant comes last, and a row a process kept before it read one has none
    token_id, user_id, login, admin_as, *rest = row
    run, rest = (rest[:4], rest[4:]) if kind == RUN else ((), rest)
    granted = bool(rest and rest[0])
    admin = kind != WORKER and is_hub_admin(config, admin_as, granted)
    who = {"admin_login": admin_as, "admin_granted": granted}
    if kind == APP:
        return Principal(user_id, login, admin, token_id, WEB, digest, **who, app_session=True)
    if kind == OAUTH:
        return Principal(user_id, login, admin, token_id, OAUTH, digest, **who, sink=rest[1])
    if not run:
        return Principal(user_id, login, admin, token_id, kind, digest, **who)
    run_id, reach, kg, project = run
    if kg:
        return Principal(user_id, login, False, token_id, kind, digest, run_id=run_id, kg_project=project)
    return Principal(user_id, login, admin, token_id, kind, digest, run_id=run_id, run_reach=frozenset(reach), **who)


async def still_live(conn: AsyncConnection, principal: Principal) -> bool:
    if principal.kind != RUN:
        return True
    return (await conn.execute(RUN_TOKEN_LIVE, {"token_id": principal.token_id})).first() is not None


def is_public(path: str) -> bool:
    return (
        path in PUBLIC_PATHS
        or path.startswith(PUBLIC_PREFIXES)
        or any(route.fullmatch(path) for route in PUBLIC_ROUTES)
    )


def unauthorized(request: Request, message: str, *, clear_cookie: bool = False) -> Response:
    response = error_response(request, 401, message, headers=WWW_AUTHENTICATE)
    if clear_cookie:  # the browser should stop sending a session that will never work again
        delete_session_cookie(response)
    return response


class _Status:
    def __init__(self, send):
        self.send = send
        self.status = 500

    async def __call__(self, message) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
        await self.send(message)


class Authenticate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "websocket" and path.startswith(PROTECTED_PREFIX):
            if any(pattern.fullmatch(path) for pattern in SELF_CHECKED_WEBSOCKETS):
                await self.app(scope, receive, send)
            else:  # fail closed: nothing here read a credential of it
                reason = "no websocket here checks a credential"
                await WebSocketClose(code=WEBSOCKET_REFUSED, reason=reason)(scope, receive, send)
            return
        worker_route = path.startswith(WORKER_PREFIX)
        if scope["type"] != "http" or not path.startswith(PROTECTED_PREFIX) or (is_public(path) and not worker_route):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        refusal = self._protocol_refusal(request) if worker_route else None
        if refusal is None and not is_public(path):
            refusal = await self._check(request, worker_route)
        answer = self.app if refusal is None else refusal
        principal = getattr(request.state, "principal", None)
        if principal is None or principal.kind != RUN:
            await answer(scope, receive, send)
            return
        with run_access_rules.acting(principal.run_id, principal.run_reach):
            if request.method not in UNSAFE_METHODS:
                await answer(scope, receive, send)
                return
            watched = _Status(send)
            try:
                await answer(scope, receive, watched)
            finally:
                engine = request.app.state.engine
                await run_access_rules.record_write(engine, principal, request.method, path, watched.status)

    async def _check(self, request: Request, worker_route: bool) -> Response | None:
        config = request.app.state.config
        hint = JOIN_HINT if worker_route else LOGIN_HINT
        authorization = request.headers.get("authorization")
        if authorization is not None:  # an explicit header wins; a bad one never falls back to the cookie
            scheme, _, token = authorization.strip().partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                return unauthorized(request, f"the Authorization header must be `Bearer <token>`: {hint}")
            token = token.strip()
            if token.startswith(INGEST_PREFIX):
                return self._ingest_refusal(request, token, worker_route)
            kind = _bearer_kind(token)
        else:
            token = request.cookies.get(SESSION_COOKIE)
            if not token:
                if worker_route:
                    return unauthorized(request, f"a worker token is required: {hint}")
                return unauthorized(request, f"sign-in required: {LOGIN_HINT}, or sign in on the web")
            kind = WEB
        refusal = self._channel_refusal(request, kind, worker_route)
        if refusal is not None:
            return refusal
        if kind == WEB and request.method in UNSAFE_METHODS:
            refusal = self._csrf_refusal(request, config, token)
            if refusal is not None:
                return refusal
        try:
            engine = engine_for(request.app.state, request.url.path)
            principal = await authenticate(engine, token, kind, config, getattr(request.app.state, "held_reads", None))
        except (
            psycopg.OperationalError,
            sa_exc.OperationalError,
            OSError,
        ) as exc:  # PoolTimeout is an OperationalError; bugs stay 500s
            log.warning("cannot check a credential: database unavailable", extra={"error": type(exc).__name__})
            return error_response(request, 503, "the hub database is unavailable; try again shortly")
        if principal is None:
            what = {
                MACHINE: "token",
                WEB: "web session",
                WORKER: "worker token",
                RUN: "run's token",
                APP: "app session",
                OAUTH: "OAuth access token",
            }
            what = what[kind]
            return unauthorized(request, f"the {what} is revoked, expired or unknown: {hint}", clear_cookie=kind == WEB)
        request.state.principal = principal
        if kind == RUN:  # after the database: a run's token that is no longer live gets 401 everywhere
            if principal.kg_project is not None:
                reason = kg_run_access.refusal(request.method, request.url.path, principal.kg_project)
            else:
                reason = run_access_rules.refusal(request.method, request.url.path, principal.run_reach)
            if reason is not None:
                log.warning("a run's token was refused", extra={"run_id": principal.run_id, "method": request.method})
                return error_response(request, 403, reason)
        return None

    @staticmethod
    def _ingest_refusal(request: Request, token: str, worker_route: bool) -> Response | None:
        # An ingest key writes signals only: decided by path and method alone, before the database.
        if worker_route or request.method != "POST" or not INGEST_ROUTE.fullmatch(request.url.path):
            return error_response(
                request, 403, "an ingest key (evi_...) only writes signals, with POST /v1/signals/{project}"
            )
        request.state.ingest_token = token
        return None

    @staticmethod
    def _protocol_refusal(request: Request) -> Response | None:
        given = request.headers.get(PROTOCOL_HEADER)
        if given is not None and given.strip() == PROTOCOL_VERSION:
            return None
        return error_response(
            request,
            426,
            f"this hub speaks version {PROTOCOL_VERSION} of the worker protocol and needs the header "
            f"{PROTOCOL_HEADER}: {PROTOCOL_VERSION}; upgrade evo-agents on the worker",
        )

    @staticmethod
    def _channel_refusal(request: Request, kind: str, worker_route: bool) -> Response | None:
        # Decided by the credential kind alone, before the database: a worker token works on the worker's routes only.
        if kind == OAUTH:
            return error_response(
                request, 403, "an OAuth access token (evc_...) opens /mcp only, the resource it was issued for"
            )
        if worker_route and kind != WORKER:
            what = {WEB: "a web session", RUN: "a run's token", APP: "an app session"}.get(kind, "a machine token")
            return error_response(
                request, 403, f"{WORKER_PREFIX}* takes a worker token (evw_...), not {what}: {JOIN_HINT}"
            )
        if not worker_route and kind == WORKER:
            return error_response(
                request, 403, f"a worker token works only on {WORKER_PREFIX}*: sign in with `evo-agents hub login`"
            )
        return None

    @staticmethod
    def _csrf_refusal(request: Request, config, session_token: str) -> Response | None:
        # Checked before the database: a forged request costs a hash and an HMAC, nothing more.
        if not config.session_secret:
            return error_response(request, 503, "web sign-in is not configured on this hub (EVO_HUB_SESSION_SECRET)")
        given = request.headers.get(CSRF_HEADER, "")
        if not given or not same(given, csrf_token(config.session_secret, hash_token(session_token))):
            return error_response(
                request,
                403,
                f"a write made with the session cookie needs the {CSRF_HEADER} header from GET /v1/auth/web/csrf",
            )
        return None


def _bearer_kind(token: str) -> str:
    for kind in (WORKER, RUN, APP, OAUTH):
        if token.startswith(PREFIXES[kind]):
            return kind
    return MACHINE


def principal(request: Request) -> Principal:
    found = getattr(request.state, "principal", None)
    if found is None:
        raise HTTPException(401, f"sign-in required: {LOGIN_HINT}", headers=WWW_AUTHENTICATE)
    return found


def admin(user: Annotated[Principal, Depends(principal)]) -> Principal:
    if not user.admin:
        raise HTTPException(403, "this needs a hub admin, a login listed in EVO_HUB_ADMINS")
    return user


CurrentUser = Annotated[Principal, Depends(principal)]
AdminUser = Annotated[Principal, Depends(admin)]
