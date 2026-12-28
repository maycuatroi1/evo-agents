"""The owner's secrets under /v1/secrets: written sealed for the runs of their projects, never handed back."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import psycopg
from fastapi import HTTPException, Request
from sqlalchemy import exc as sa_exc
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.credentials.core import (
    DEFAULT_GIT_USERNAME,
    FORGE_KIND,
    GITHUB_HOST,
    MAX_SECRET_BYTES,
    MAX_SECRETS_PER_OWNER,
    PROVIDER_KIND,
    env_name_refusal,
    normalize_origin,
)
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.models.oauth import OAUTH_ENV_VAR, OAuthTokens
from evo_agents.hub.server.accounts.repository.choice import clear_relogin
from evo_agents.hub.server.accounts.repository.oauth import drop_tokens, seal_tokens, store_tokens
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, secret_aad
from evo_agents.hub.server.credentials.models.secrets import (
    MAX_URL_PREFIX_CHARS,
    NO_KEY,
    NO_SECRET,
    PROVIDER_HOLDS,
    REBIND_BOTH,
    REBIND_NEITHER,
    URL_PREFIX,
    Secret,
    SecretRebind,
    SecretWrite,
    SecretWritten,
)
from evo_agents.hub.server.credentials.repository import secrets as repository
from evo_agents.hub.server.credentials.repository.share_views import shares_of
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds

log = logging.getLogger(__name__)


async def owned_secrets(conn: AsyncConnection, owner_id: int, name: str | None = None) -> list[Secret]:
    rows = await repository.owned_secret_rows(conn, owner_id, name)
    shares = await shares_of(conn, [row.id for row in rows])
    return [Secret(**row._mapping, shares=shares.get(row.id, [])) for row in rows]


async def list_owned(engine: AsyncEngine, owner_id: int) -> list[Secret]:
    async with UnitOfWork(engine) as conn:
        return await owned_secrets(conn, owner_id)


def sealer_of(request: Request) -> Sealer:
    sealer: Sealer | None = request.app.state.sealer
    if sealer is None:
        missing = ", ".join(request.app.state.config.credentials_missing()) or "EVO_HUB_SECRETS_KEY"
        raise HTTPException(503, NO_KEY.format(missing=missing))
    return sealer


def _url_prefix(text: str) -> str:
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError:
        parts, port = None, None
    if parts is None or parts.scheme.lower() != "https" or not parts.hostname:
        raise Unprocessable("url_prefix must be an https URL, such as https://gitlab.example.org/group")
    if parts.username is not None or parts.password is not None:
        raise Unprocessable(
            "url_prefix may not hold a user or a password: send the user as username and the token as value"
        )
    if parts.query or parts.fragment or (port is not None and not 0 < port < 65536):
        raise Unprocessable("url_prefix is a host and a path, without a query, a fragment or a port out of range")
    prefix = normalize_origin(text)
    if len(prefix) > MAX_URL_PREFIX_CHARS or not URL_PREFIX.fullmatch(prefix):
        raise Unprocessable(
            "url_prefix must be https://host[:port][/path], whose host has letters, digits, '.', '-' and '_' only"
        )
    return prefix


def audit_target(secret_id: int) -> str:
    return f"secret:{secret_id}"


def _target(body: SecretWrite) -> tuple[str | None, str | None, str | None]:
    if body.kind == "env":
        if body.url_prefix is not None or body.username is not None:
            raise Unprocessable("url_prefix and username belong to a secret of kind git, not env")
        if body.env_var is None:
            raise Unprocessable("a secret of kind env needs env_var, the variable it sets")
        refusal = env_name_refusal(body.env_var)
        if refusal is not None:
            raise Unprocessable(refusal)
        return body.env_var, None, None
    for field_name in ("env_var", "environment"):
        if getattr(body, field_name) is not None:
            raise Unprocessable(f"{field_name} belongs to a secret of kind env, not {body.kind}")
    if body.url_prefix is None:
        raise Unprocessable(
            f"a secret of kind {body.kind} needs url_prefix, the https prefix of the origins it answers for"
        )
    if body.kind == FORGE_KIND:
        if body.username is not None:
            raise Unprocessable("a secret of kind forge takes no username: GitLab reads the token from a header")
        prefix = _url_prefix(body.url_prefix)
        if urlsplit(prefix).hostname == GITHUB_HOST:
            raise Unprocessable(
                "a secret of kind forge is for GitLab: on github.com the hub merges by the Curator's tiers"
            )
        return None, prefix, None
    return None, _url_prefix(body.url_prefix), body.username or DEFAULT_GIT_USERNAME


def _forge_refusal(body: SecretWrite) -> str | None:
    if body.kind == FORGE_KIND and body.expires_at is None:
        return "a secret of kind forge needs expires_at: set the end of the GitLab token it holds"
    return None


def _oauth(body: SecretWrite) -> OAuthTokens | None:
    oauth = body.oauth
    if oauth is None:
        return None
    if body.kind != "env" or body.env_var != OAUTH_ENV_VAR:
        raise Unprocessable(f"oauth belongs to a secret of kind env for {OAUTH_ENV_VAR}")
    if body.expires_at is not None and body.expires_at != oauth.access_expires_at:
        raise Unprocessable("expires_at of an account of OAuth is the end of its access token: leave it out")
    return oauth


def _value(body: SecretWrite) -> str:
    value = body.value.get_secret_value()
    if len(value.encode()) > MAX_SECRET_BYTES:
        raise Unprocessable(f"a secret's value is at most {MAX_SECRET_BYTES} bytes of UTF-8")
    if "\x00" in value:
        raise Unprocessable("a secret's value may not hold a NUL character")
    if body.kind == "git" and ("\n" in value or "\r" in value):
        raise Unprocessable("the value of a secret of kind git is one line: git's credential protocol has no other")
    if body.kind == FORGE_KIND and ("\n" in value or "\r" in value):
        raise Unprocessable("the value of a secret of kind forge is one line: an HTTP header holds it")
    return value


def unique_names(values: list[str]) -> list[str]:
    seen, kept = set(), []
    for value in values:
        if value.lower() not in seen:
            seen.add(value.lower())
            kept.append(value)
    return kept


async def writable_projects(conn: AsyncConnection, user: Principal, names: list[str], kind: str) -> list[int]:
    needed = "admin" if kind == FORGE_KIND else "writer"
    ids = []
    for name in names:
        access = await project_access(conn, user, name)
        if not holds(access.role, needed):
            role = access.role or "no role"
            raise Forbidden(
                f"a secret of kind {kind} for project {name} needs the {needed} role on it; you hold {role}"
            )
        ids.append(access.project_id)
    return ids


async def own_workers(conn: AsyncConnection, user: Principal, names: list[str]) -> list[int]:
    if not names:
        return []
    found = await repository.worker_ids(conn, user.user_id, names)
    for name in names:
        if name.lower() not in found:
            raise Forbidden(
                f"{name} is not a worker of yours: a secret binds only to your own workers that are not revoked "
                "(GET /v1/workers)",
            )
    return [found[name.lower()] for name in names]


async def own_pools(conn: AsyncConnection, user: Principal, names: list[str]) -> list[int]:
    if not names:
        return []
    found = await repository.pool_ids(conn, user.user_id, names)
    for name in names:
        if name.lower() not in found:
            raise Forbidden(
                f"{name} is not a worker pool of yours: a secret binds only to your own pools (GET /v1/worker-pools)",
            )
    return [found[name.lower()] for name in names]


def both_refusal(workers: list[str], pools: list[str]) -> str | None:
    if workers and pools:
        return "bind it to workers or to pools, not both: a pool covers each of its nodes already"
    return None


def personal_refusal(kind: str, projects: list[str], workers: list[str], pools: list[str]) -> str | None:
    if projects:
        return None
    if kind == FORGE_KIND:
        return "a secret of kind forge needs a project: the hub drives the merge requests of its projects with it"
    if workers or pools:
        return "a secret bound to no project takes no workers or pools: no run gets it until it is bound to a project"
    return None


def binding_refusal(kind: str, workers: list[str], pools: list[str]) -> str | None:
    if kind == FORGE_KIND and (workers or pools):
        return "a secret of kind forge binds to no worker or pool: only the hub uses it, and no run is ever leased it"
    return both_refusal(workers, pools)


@dataclass(frozen=True)
class Checked:
    target: tuple[str | None, str | None, str | None]
    value: str
    oauth: OAuthTokens | None
    expires_at: datetime | None
    projects: list[str]
    workers: list[str]
    pools: list[str]
    sealed: Sealed

    def __repr__(self) -> str:  # the value stays out of tracebacks and logs
        return f"Checked(target={self.target!r}, value=***)"


def checked_write(sealer: Sealer, user: Principal, name: str, body: SecretWrite) -> Checked:
    target = _target(body)
    value = _value(body)
    oauth = _oauth(body)
    expires_at = oauth.access_expires_at if oauth is not None else body.expires_at
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise Unprocessable("expires_at is past already: a secret's end is in the future")
    refusal = (
        _forge_refusal(body)
        or binding_refusal(body.kind, body.workers, body.pools)
        or personal_refusal(body.kind, body.projects, body.workers, body.pools)
    )
    if refusal is not None:
        raise Unprocessable(refusal)
    projects, workers, pools = unique_names(body.projects), unique_names(body.workers), unique_names(body.pools)
    sealed = sealer.seal(value, secret_aad(user.user_id, name, body.kind))
    return Checked(target, value, oauth, expires_at, projects, workers, pools, sealed)


async def put(
    engine: AsyncEngine, sealer: Sealer, user: Principal, name: str, body: SecretWrite, write: Checked
) -> SecretWritten:
    from evo_agents.hub.server.triage.service import ready

    async with UnitOfWork(engine) as conn:
        env_var, url_prefix, username = write.target
        sealed = write.sealed
        project_ids = await writable_projects(conn, user, write.projects, body.kind)
        worker_ids = await own_workers(conn, user, write.workers)
        pool_ids = await own_pools(conn, user, write.pools)
        await repository.lock_owner(conn, user.user_id)
        if await repository.provider_holds(conn, user.user_id, name):
            raise Conflict(PROVIDER_HOLDS.format(name=name))
        live = await repository.live_secrets(conn, user.user_id, name)
        if live >= MAX_SECRETS_PER_OWNER:
            raise Conflict(f"you keep {MAX_SECRETS_PER_OWNER} secrets already: delete one before adding another")
        try:
            secret_id, created = await repository.upsert(
                conn,
                user.user_id,
                name,
                kind=body.kind,
                env_var=env_var,
                url_prefix=url_prefix,
                username=username,
                environment=body.environment,
                sealed=sealed.ciphertext,
                nonce=sealed.nonce,
                key_id=sealed.key_id,
                expires_at=write.expires_at,
            )
        except sa_exc.IntegrityError as exc:
            if not isinstance(exc.orig, psycopg.errors.CheckViolation):
                raise
            raise Unprocessable("the secrets table refused this secret's kind, target or username") from None
        await repository.bind_secret(conn, secret_id, project_ids, worker_ids, pool_ids)
        if write.oauth is not None:
            await store_tokens(conn, secret_id, seal_tokens(sealer, secret_id, write.value, write.oauth))
            await clear_relogin(conn, secret_id)
        else:
            await drop_tokens(conn, secret_id)
        target = audit_target(secret_id)
        await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_PUT, target=target)
        if body.kind == "env":
            await ready.close_waiting(conn, user.user_id, env_var)
        (secret,) = await owned_secrets(conn, user.user_id, name)
        extra = {
            "secret": name,
            "kind": body.kind,
            "login": user.login,
            "replaced": not created,
            "key_id": sealed.key_id,
        }
        log.info("secret written", extra=extra)
        return SecretWritten(**secret.model_dump(), created=created)


@dataclass(frozen=True)
class Rebinding:
    projects: list[str] | None
    workers: list[str] | None
    pools: list[str] | None


def rebinding(body: SecretRebind) -> Rebinding:
    if body.projects is None and body.workers is None and body.pools is None:
        raise Unprocessable(REBIND_NEITHER)
    if body.workers is not None and body.pools is not None:
        raise Unprocessable(REBIND_BOTH)
    projects = None if body.projects is None else unique_names(body.projects)
    if body.workers is None and body.pools is None:
        return Rebinding(projects, None, None)
    return Rebinding(projects, unique_names(body.workers or []), unique_names(body.pools or []))


def binding_text(secret: Secret) -> str:
    if secret.workers:
        where = "workers=" + ",".join(secret.workers)
    elif secret.pools:
        where = "pools=" + ",".join(secret.pools)
    else:
        where = "anywhere"
    return f"projects={','.join(secret.projects)} {where}"


async def rebind(engine: AsyncEngine, user: Principal, name: str, change: Rebinding) -> Secret:
    from evo_agents.hub.server.triage.service import ready

    async with UnitOfWork(engine) as conn:
        row = await repository.live_secret(conn, user.user_id, name)
        if row is None:
            raise NotFound(NO_SECRET.format(name=name))
        if row.kind == PROVIDER_KIND:
            raise Conflict(PROVIDER_HOLDS.format(name=name))
        if change.workers is None:
            worker_ids, pool_ids = await repository.bound_targets(conn, row.id)
        else:
            refusal = binding_refusal(row.kind, change.workers, change.pools or [])
            if refusal is not None:
                raise Unprocessable(refusal)
            worker_ids = await own_workers(conn, user, change.workers)
            pool_ids = await own_pools(conn, user, change.pools or [])
        if change.projects is None:
            project_ids = await repository.bound_projects(conn, row.id)
            if not project_ids:
                raise Conflict(f"secret {name} is bound to no project: write it whole with PUT, naming them")
        else:
            project_ids = await writable_projects(conn, user, change.projects, row.kind)
        await repository.bind_secret(conn, row.id, project_ids, worker_ids, pool_ids)
        if row.kind == "env":
            await ready.close_waiting(conn, user.user_id, row.env_var)
        (secret,) = await owned_secrets(conn, user.user_id, name)
        target = f"{audit_target(row.id)} {binding_text(secret)}"
        await audit.record(
            conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_REBIND, target=target
        )
        extra = {
            "secret": name,
            "login": user.login,
            "projects": len(project_ids),
            "workers": len(worker_ids),
            "pools": len(pool_ids),
        }
        log.info("secret rebound", extra=extra)
        return secret


async def delete(engine: AsyncEngine, user: Principal, name: str) -> None:
    async with UnitOfWork(engine) as conn:
        secret_id = await repository.deletable_secret(conn, user.user_id, name)
        if secret_id is None:
            raise NotFound(NO_SECRET.format(name=name))
        revoked = await repository.retire_secret(conn, secret_id, user.user_id)
        target = audit_target(secret_id)
        await audit.record(
            conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_DELETE, target=target
        )
        log.info("secret deleted", extra={"secret": name, "login": user.login, "leases_revoked": revoked})
