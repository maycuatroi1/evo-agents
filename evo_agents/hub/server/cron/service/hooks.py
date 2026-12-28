"""The signed inbound webhook of an agent cron job: turning it on, rotating and turning off its secret, and the
deliveries that add a fire as run now does (``docs/hub.md``, Cron jobs)."""

from __future__ import annotations

import hmac
import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub import webhook_events
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.cron.models import CronHookFired, CronHookSecret, CronJobOut
from evo_agents.hub.server.cron.repository import hooks as store
from evo_agents.hub.server.cron.repository import store as cron_store
from evo_agents.hub.server.cron.service import jobs
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import HOOKS_PREFIX, Principal
from evo_agents.hub.server.webhooks.models import SECRET_BYTES, SECRET_PREFIX

log = logging.getLogger(__name__)

PATH = f"{HOOKS_PREFIX}cron"
HOOK_ID_BYTES = 24
HOOK_ID = r"^[A-Za-z0-9_-]{32}$"
TOLERANCE_SECONDS = 300
MAX_BODY_BYTES = 1024 * 1024
DELIVERY = re.compile(r"[\x21-\x7e]{1,200}")
REFUSED = "the signature, timestamp or delivery id of this request is not valid for any webhook of this hub"
GITHUB_BODIES = (b"{", b"payload=")
GITHUB_PING = "ping"
_DECOY = SECRET_PREFIX + "0" * 43


def hook_aad(job_id: int) -> bytes:
    return f"cron-hook:{job_id}".encode()


def _sealer(sealer: Sealer | None, config: HubConfig) -> Sealer:
    if sealer is None:
        missing = ", ".join(config.credentials_missing()) or "EVO_HUB_SECRETS_KEY"
        raise HTTPException(503, f"cron webhooks need the hub's secrets key to seal their secrets: set {missing}")
    return sealer


def _owner(access: ProjectAccess, user: Principal, job: cron_store.Job) -> None:
    if not jobs.can_change(access, user, job):
        raise Forbidden(
            f"the webhook of cron job {job.name} fires runs as its owner ({job.owner}), so only they, holding the "
            f"writer role on project {access.name}, turn it on or rotate its secret"
        )


async def enable(
    engine: AsyncEngine, sealer: Sealer | None, config: HubConfig, user: Principal, project: str, name: str
) -> CronHookSecret:
    sealer = _sealer(sealer, config)
    secret = SECRET_PREFIX + secrets.token_urlsafe(SECRET_BYTES)
    async with UnitOfWork(engine) as conn:
        access, job = await jobs.managed(conn, user, project, name, "turning on the webhook of")
        _owner(access, user, job)
        if job.kind != "agent":
            raise Unprocessable(f"cron job {name} is of kind {job.kind}: only a job of kind agent takes a webhook")
        sealed = sealer.seal_stored(secret, hook_aad(job.id))
        hook_id = await store.hook_id_of(conn, job.id)
        rotated = hook_id is not None
        if hook_id is None:
            hook_id = secrets.token_urlsafe(HOOK_ID_BYTES)
            await store.put(conn, job.id, hook_id, sealed, user.user_id)
        else:
            await store.reseal(conn, job.id, sealed)
        action = audit.CRON_HOOK_ROTATE if rotated else audit.CRON_HOOK_ON
        await Auditor.of(conn, user, access).record(action, f"{access.name} cron={name}")
    log.info("cron webhook secret set", extra={"project": project, "cron_job": name, "rotated": rotated})
    path = f"{PATH}/{hook_id}"
    url = f"{config.public_url.rstrip('/')}{path}" if config.public_url else None
    return CronHookSecret(project=project, name=name, path=path, url=url, secret=secret, rotated=rotated)


async def disable(engine: AsyncEngine, user: Principal, project: str, name: str) -> CronJobOut:
    async with UnitOfWork(engine) as conn:
        access, job = await jobs.managed(conn, user, project, name, "turning off the webhook of")
        if await store.remove(conn, job.id):
            await Auditor.of(conn, user, access).record(audit.CRON_HOOK_OFF, f"{access.name} cron={name}")
        held = await cron_store.one(conn, access.project_id, name)
        assert held is not None
        return await jobs.shown(conn, access, user, held)


def _fresh(timestamp: str, now: float) -> bool:
    if not timestamp.isdigit() or len(timestamp) > 12:
        return False
    return abs(now - int(timestamp)) <= TOLERANCE_SECONDS


def _open(sealer: Sealer | None, hook: store.Hook | None) -> str | None:
    if sealer is None or hook is None:
        return None
    try:
        return sealer.open_stored(hook.sealed_secret, hook_aad(hook.job_id))
    except Exception:  # a secret sealed under a key this hub no longer holds verifies nothing
        log.warning("cron webhook secret could not be opened", extra={"cron_job_id": hook.job_id})
        return None


def _refused() -> HTTPException:
    return HTTPException(401, REFUSED)


async def _hook(engine: AsyncEngine, sealer: Sealer | None, hook_id: str) -> tuple[store.Hook | None, str | None]:
    async with engine.connect() as conn:
        hook = await store.by_hook_id(conn, hook_id)
    return hook, _open(sealer, hook)


def _matches(expected: str, signature: str | None) -> bool:
    return hmac.compare_digest(expected.encode(), (signature or "").encode())


async def deliver(
    engine: AsyncEngine,
    sealer: Sealer | None,
    hook_id: str,
    timestamp: str | None,
    delivery: str | None,
    signature: str | None,
    body: bytes,
) -> CronHookFired:
    hook, secret = await _hook(engine, sealer, hook_id)
    expected = webhook_events.signature(secret or _DECOY, timestamp or "", body)
    valid = _matches(expected, signature) & (secret is not None) & _fresh(timestamp or "", time.time())
    valid &= DELIVERY.fullmatch(delivery or "") is not None
    if not valid or hook is None or delivery is None or signature is None:
        raise _refused()
    return await _fire(engine, hook, hook_id, signature, delivery)


async def deliver_github(
    engine: AsyncEngine,
    sealer: Sealer | None,
    hook_id: str,
    event: str | None,
    delivery: str | None,
    signature: str | None,
    body: bytes,
) -> CronHookFired | None:
    hook, secret = await _hook(engine, sealer, hook_id)
    expected = webhook_events.body_signature(secret or _DECOY, body)
    valid = _matches(expected, signature) & (secret is not None) & body.startswith(GITHUB_BODIES)
    valid &= DELIVERY.fullmatch(delivery or "") is not None
    if not valid or hook is None or delivery is None or signature is None:
        raise _refused()
    ping = event == GITHUB_PING
    return await _fire(engine, hook, hook_id, store.GITHUB + signature, store.GITHUB + delivery, fires=not ping)


async def _fire(
    engine: AsyncEngine, hook: store.Hook, hook_id: str, signature: str, delivery: str, *, fires: bool = True
) -> CronHookFired | None:
    now = datetime.now(UTC)
    async with UnitOfWork(engine) as conn:
        job = await cron_store.by_id(conn, hook.job_id, lock=True)
        if job is None or job.kind != "agent":
            raise _refused()
        if await store.by_hook_id(conn, hook_id) != hook:
            raise _refused()
        # the delivery id is not signed, so a replay with a new id is caught by its signature
        forget_before = now - timedelta(seconds=2 * TOLERANCE_SECONDS)
        if not await store.take_delivery(conn, job.id, signature, delivery, forget_before):
            raise _refused()
        if not fires:
            return None
        if job.paused_at is not None:
            raise Conflict(f"cron job {job.name} is paused: resume it to take deliveries")
        if await store.pending(conn, job.id):
            raise Conflict(f"a fire of cron job {job.name} waits for the hub's next pass already: retry later")
        fire = await cron_store.add_fire(conn, job.id, now, manual=True, hook=True)
        if fire is None:
            raise Conflict(f"cron job {job.name} was fired at this moment already: retry later")
        await Auditor(conn, job.project_id).record(audit.CRON_HOOK_FIRE, f"{job.project} cron={job.name}")
    log.info("cron job fired by its webhook", extra={"cron_job_id": job.id, "fire": fire["id"]})
    return CronHookFired(fire_id=fire["id"], scheduled_for=fire["scheduled_for"])
