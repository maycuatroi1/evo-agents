"""A copy of the owner's secret from one hub to another, the value sealed from hub to hub (``evo-agents hub secret
copy``, ``docs/credentials.md``, section "Copy a secret to another hub").

1. On the hub the secret goes to, POST /v1/secret-transfers opens a request for the caller's secret ``name`` from the
   hub at ``source``: a random token, an X25519 key pair drawn for it alone (``sealing.transfer_keypair``), whose
   private half the hub keeps sealed under its own key (``transfer_aad``) and never hands out, and an end
   TRANSFER_SECONDS later. GET /v1/secret-transfers/{token}/key answers its public half to anyone who has the token,
   while the request is open.
2. On the hub the secret comes from, POST /v1/secrets/{name}/seal, by the secret's owner alone, fetches that public
   key from the hub at ``to`` itself (``fetch_key``), never from the caller, so the caller cannot put a key of their own
   in its place; it opens the value under its own key and seals it, with the secret's kind and target, to that key
   (``sealing.seal_to``: X25519 with a key pair drawn for the one value, HKDF-SHA256, AES-256-GCM bound to the token and
   the name). It answers the sealed value alone and writes the audit row secret.copy_out.
3. On the hub the secret goes to, POST /v1/secret-transfers/{token} with that sealed value, by the member who opened
   the request: the request is marked used and its private key dropped before anything else, so it opens one value
   once, and a request used or past its end is refused (409). The hub opens the value with the private key and writes
   it as the caller's secret ``name``, as PUT /v1/secrets/{name} does (``service.secrets.put``, its checks and its audit
   row secret.put), bound to the request's project, on any worker of the caller; then the audit row secret.copy_in.

The CLI carries the public key's token and the sealed value, never the value: no answer of either hub holds it, nor
does any log line or audit row. A request expired unused loses its private key at the next request this hub opens.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import Request
from pydantic import SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.service.probe import pinned_url
from evo_agents.hub.server.base.errors import Conflict, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.sealing import (
    TRANSFER_KEY_BYTES,
    Sealed,
    Sealer,
    Unsealable,
    open_from,
    seal_to,
    secret_aad,
    transfer_aad,
    transfer_keypair,
    transfer_value_aad,
)
from evo_agents.hub.server.credentials.models.secrets import NO_SECRET, SecretWrite, SecretWritten
from evo_agents.hub.server.credentials.models.transfers import (
    SealedSecret,
    SealedValue,
    SecretSeal,
    TransferComplete,
    TransferKey,
    TransferOpen,
)
from evo_agents.hub.server.credentials.repository import secrets as secret_rows
from evo_agents.hub.server.credentials.repository import transfers as repository
from evo_agents.hub.server.credentials.service.secrets import audit_target, checked_write, put, writable_projects
from evo_agents.hub.server.public_endpoint import EndpointRefused, host_refusal, public_addresses
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)

TRANSFER_SECONDS = 600  # how long a request stays open
TOKEN_BYTES = 24  # 32 characters of base64url
FETCH_TIMEOUT = 10.0
MAX_KEY_ANSWER_BYTES = 4096
NO_TRANSFER = "you have no request to copy a secret by this token on this hub: open one with POST /v1/secret-transfers"
CLOSED = "this request to copy a secret is {why}: open another with POST /v1/secret-transfers"

KeyFetch = Callable[[str, str], Awaitable[dict]]  # (hub URL, token) -> the answer of GET .../{token}/key


def hub_url(text: str, field: str) -> str:
    """``text`` as https://host[:port][/path] or http to a loopback host, without a user, query or fragment; 422
    otherwise. It names a hub in an audit row, never anything more."""
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError:
        parts, port = None, None
    loopback = parts is not None and parts.hostname in ("127.0.0.1", "::1", "localhost")
    if parts is None or not parts.hostname or not (parts.scheme == "https" or (parts.scheme == "http" and loopback)):
        raise Unprocessable(f"{field} must be the https URL of a hub, such as https://agents.northwind.example")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise Unprocessable(f"{field} is the URL of a hub: no user, password, query or fragment")
    netloc = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    if port is not None:
        netloc += f":{port}"
    return urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))


# 1. The hub the secret goes to opens a request


async def open_transfer(engine: AsyncEngine, sealer: Sealer, user: Principal, body: TransferOpen) -> TransferKey:
    """A request to copy the caller's secret ``body.name`` here, with the public half of its key pair."""
    source = hub_url(body.source, "source")
    private, public = transfer_keypair()
    token = secrets.token_urlsafe(TOKEN_BYTES)
    sealed = sealer.seal_bytes(private, transfer_aad(token))
    expires_at = datetime.now(UTC) + timedelta(seconds=TRANSFER_SECONDS)
    async with UnitOfWork(engine) as conn:
        project_id = None
        if body.project is not None:
            (project_id,) = await writable_projects(conn, user, [body.project], "env")
        await repository.wipe_expired(conn)
        transfer_id = await repository.add(
            conn,
            token=token,
            owner_id=user.user_id,
            name=body.name,
            project_id=project_id,
            source_url=source,
            public_key=public,
            sealed=sealed,
            expires_at=expires_at,
        )
    log.info("secret transfer opened", extra={"transfer_id": transfer_id, "login": user.login, "source": source})
    return TransferKey(
        id=transfer_id,
        token=token,
        name=body.name,
        public_key=base64.b64encode(public).decode(),
        expires_at=expires_at,
    )


async def transfer_key(engine: AsyncEngine, token: str) -> TransferKey:
    """The public key of request ``token`` while it is open; 404 otherwise."""
    async with UnitOfWork(engine) as conn:
        row = await repository.open_key(conn, token)
    if row is None:
        raise NotFound("no open request to copy a secret has this token on this hub")
    public_key = base64.b64encode(row.public_key).decode()
    return TransferKey(id=row.id, token=token, name=row.name, public_key=public_key, expires_at=row.expires_at)


# 2. The hub the secret comes from seals it to that request's key


async def fetch_key(url: str, token: str) -> dict:
    """The answer of GET {url}/v1/secret-transfers/{token}/key, asked of the hub at ``url`` itself: https to a host
    whose every address is public, at the address checked, no redirect followed (``public_endpoint``)."""
    target = f"{url}/v1/secret-transfers/{token}/key"
    parts = urlsplit(target)
    host = (parts.hostname or "").lower().rstrip(".")
    refusal = "the hub calls another hub over https only" if parts.scheme != "https" else host_refusal(host)
    if refusal is not None:
        raise EndpointRefused(refusal)
    address = (await public_addresses(target))[0]
    headers = {"Accept": "application/json", "Host": parts.netloc}
    async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=False) as client:
        request = client.build_request(
            "GET", pinned_url(target, address), headers=headers, extensions={"sni_hostname": host}
        )
        answer = await client.send(request)
        body = (await answer.aread())[:MAX_KEY_ANSWER_BYTES]
    if answer.status_code != 200:
        raise EndpointRefused(f"the hub at {host} answered HTTP {answer.status_code} for the request's key")
    return json.loads(body)


def key_fetch_of(request: Request) -> KeyFetch:
    """How this hub asks another for a request's key: ``fetch_key``, unless the app was given another (a test's)."""
    return getattr(request.app.state, "secret_transfer_fetch", None) or fetch_key


def _public_key(answer: dict, name: str, token: str) -> tuple[int, bytes]:
    """(id, public key) of the request the other hub answered for ``token``; 422 unless it is open and for ``name``."""
    try:
        key = TransferKey.model_validate(answer)
        public = base64.b64decode(key.public_key, validate=True)
    except (ValidationError, ValueError, binascii.Error):
        raise Unprocessable("the hub at --to did not answer a request's key") from None
    if key.token != token or key.name != name:
        raise Unprocessable(f"the request of the hub at --to is for secret {key.name}, not {name}")
    if key.expires_at <= datetime.now(UTC):
        raise Conflict(CLOSED.format(why="past its end"))
    if len(public) != TRANSFER_KEY_BYTES:
        raise Unprocessable("the hub at --to answered a key that is not X25519")
    return key.id, public


async def seal_for(
    engine: AsyncEngine, sealer: Sealer, user: Principal, name: str, body: SecretSeal, fetch: KeyFetch
) -> SealedSecret:
    """The caller's secret ``name`` sealed to the key of request ``body.transfer`` of the hub at ``body.to``; one audit
    row secret.copy_out."""
    to = hub_url(body.to, "to")
    async with UnitOfWork(engine) as conn:
        row = await repository.sealed_secret(conn, user.user_id, name)
    if row is None:
        raise NotFound(NO_SECRET.format(name=name))
    try:
        answer = await fetch(to, body.transfer)
    except EndpointRefused as exc:
        raise Unprocessable(f"cannot ask the hub at --to for the request's key: {exc}") from None
    except (httpx.HTTPError, ValueError):
        raise Unprocessable("cannot ask the hub at --to for the request's key: it did not answer") from None
    transfer_id, public = _public_key(answer if isinstance(answer, dict) else {}, name, body.transfer)
    stored = Sealed(bytes(row.sealed), bytes(row.nonce), row.key_id)
    try:
        value = sealer.open(stored, secret_aad(user.user_id, name, row.kind))
    except Unsealable:
        raise Conflict(f"this hub cannot open secret {name} under its key now: set it again first") from None
    carried = {
        "name": name,
        "kind": row.kind,
        "env_var": row.env_var,
        "url_prefix": row.url_prefix,
        "username": row.username,
        "environment": row.environment,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "value": value,
    }
    sealed = seal_to(public, json.dumps(carried).encode(), body.transfer, transfer_value_aad(body.transfer, name))
    carried.clear()
    async with UnitOfWork(engine) as conn:
        target = f"{audit_target(row.id)} to={to} transfer={transfer_id}"
        await audit.record(
            conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_COPY_OUT, target=target
        )
    log.info("secret sealed for another hub", extra={"secret_id": row.id, "login": user.login, "to": to})
    return SealedSecret(to=to, transfer=body.transfer, sealed=SealedValue(**sealed))


# 3. The hub the secret goes to opens it and keeps it


def _write(carried: dict, project: str | None) -> SecretWrite:
    try:
        return SecretWrite(
            kind=carried["kind"],
            env_var=carried.get("env_var"),
            url_prefix=carried.get("url_prefix"),
            username=carried.get("username"),
            environment=carried.get("environment"),
            expires_at=carried.get("expires_at"),
            projects=[project] if project else [],
            value=SecretStr(carried["value"]),
        )
    except (KeyError, TypeError, ValidationError):  # no message of pydantic: it would repeat the value
        raise Unprocessable("the sealed value opened, but it is not a secret this hub keeps") from None


async def complete(
    engine: AsyncEngine, sealer: Sealer, user: Principal, token: str, body: TransferComplete
) -> SecretWritten:
    """Open the value sealed to request ``token`` and keep it as the caller's secret; one audit row secret.copy_in
    besides secret.put."""
    async with UnitOfWork(engine) as conn:
        row = await repository.claim(conn, token, user.user_id)
        if row is None:
            raise NotFound(NO_TRANSFER)
        if row.used_at is not None or row.sealed_key is None:
            raise Conflict(CLOSED.format(why="used already"))
        await repository.use(conn, row.id)  # before anything else, and kept: one try a request, its key gone
    if row.expired:
        raise Conflict(CLOSED.format(why="past its end"))
    private = sealer.open_bytes(Sealed(bytes(row.sealed_key), bytes(row.nonce), row.key_id), transfer_aad(token))
    try:
        opened = open_from(private, body.sealed.model_dump(), token, transfer_value_aad(token, row.name))
        carried = json.loads(opened)
    except (Unsealable, ValueError):
        raise Unprocessable(
            "the sealed value does not open with this request's key: it was sealed for another"
        ) from None
    if not isinstance(carried, dict) or carried.get("name") != row.name:
        raise Unprocessable(f"the sealed value is not secret {row.name}, which this request is for")
    write = _write(carried, row.project)
    carried.clear()
    checked = checked_write(sealer, user, row.name, write)
    written = await put(engine, sealer, user, row.name, write, checked)
    async with UnitOfWork(engine) as conn:
        secret = await secret_rows.live_secret(conn, user.user_id, row.name)
        await repository.wrote(conn, row.id, secret.id)
        target = f"{audit_target(secret.id)} from={row.source_url} transfer={row.id}"
        await audit.record(
            conn, actor_id=user.user_id, token_id=user.token_id, action=audit.SECRET_COPY_IN, target=target
        )
    extra = {"secret_id": secret.id, "login": user.login, "source": row.source_url, "transfer_id": row.id}
    log.info("secret copied from another hub", extra=extra)
    return written
