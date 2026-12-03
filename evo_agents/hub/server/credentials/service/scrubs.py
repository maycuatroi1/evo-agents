"""Scrub a leaked value from what the hub keeps of a project: ``evo-agents hub secret scrub`` (docs/credentials.md).

``start`` is POST /v1/projects/{project}/secret-scrubs, for an admin of the project only. In one transaction it
replaces the value with ``***`` in the run events, the runs' titles and texts, the chat messages, the inbox, the
notices, the decisions and the answers of the project (``repository.scrubs.FIELDS``): the value itself, its URL-encoded
and URL-decoded forms and each line of 16 characters or more of a value of several lines (``log.registered_forms``),
as they read in text and in JSON. In the same transaction it queues a build of the project's graph, when the project
has one, so the next snapshot holds the masked texts; writes the audit row, with the counts by kind and the first 8
hex digits of the value's SHA-256, never the value; and queues the job hub.secret_scrub_scan with the value sealed in
the scrub's row. The value is registered with the hub's log while the request runs, so no line of it is logged.

The job (``scan``) reads every part of the project's transcripts from the blob store and keeps the ids of the sessions
whose lines hold a form of the value; the parts themselves are not rewritten (a chain of hashes holds them), so ``hub
sessions delete`` deletes those sessions. The sealed value leaves the row when the scan ends, done or failed. ``show``
is GET /v1/projects/{project}/secret-scrubs/{id}, which the CLI reads until the scan ended.

What a scrub replaced cannot be put back: that is its purpose.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import jobs
from evo_agents.hub.kg.build.queue import QueueBusy, queue_build
from evo_agents.hub.log import MASK, register_secret, registered_forms, scrub, unregister_secret
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.scrubs import KINDS, MIN_SCRUB_CHARS, SHA256_PREFIX_CHARS, SecretScrub
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, scrub_aad
from evo_agents.hub.server.credentials.repository import scrubs as repository
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.sessions.facets import job as facet_job
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

NOT_ADMIN = "scrubbing a value from project {project} needs the admin role on it; you hold {held}"
NO_SCRUB = "project {project} has no scrub {scrub_id}"


def forms(value: str) -> list[str]:
    """The forms of ``value`` a scrub masks, longest first: the value, its URL forms and its lines (``registered_forms``),
    each of at least ``MIN_SCRUB_CHARS`` characters."""
    return sorted((form for form in registered_forms(value) if len(form) >= MIN_SCRUB_CHARS), key=len, reverse=True)


def json_forms(found: list[str]) -> list[str]:
    """``found`` as JSON text holds them, between the quotes of a string."""
    return list(dict.fromkeys(json.dumps(form, ensure_ascii=False)[1:-1] for form in found))


def masker(found: list[str]):
    """(mask a text, mask a JSON value): each form of ``found`` replaced with ``***``, in every string and key."""

    def text(value: str) -> str:
        for form in found:
            if form in value:
                value = value.replace(form, MASK)
        return value

    def data(value):
        if isinstance(value, str):
            return text(value)
        if isinstance(value, dict):
            return {text(key): data(item) for key, item in value.items()}
        if isinstance(value, list):
            return [data(item) for item in value]
        return value

    return text, data


def sha256_prefix(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:SHA256_PREFIX_CHARS]


def need_admin(access) -> None:
    if not holds(access.role, "admin"):
        raise HTTPException(403, NOT_ADMIN.format(project=access.name, held=access.role or "no grant"))


def as_scrub(row) -> SecretScrub:
    return SecretScrub(
        id=row.id,
        project=row.project,
        value_sha256=row.value_sha256,
        counts=row.counts,
        kg_build=row.kg_build_id,
        state=row.state,
        sessions=row.sessions,
        error=row.error,
        created_at=row.created_at,
        scanned_at=row.scanned_at,
    )


async def mask_project(conn: AsyncConnection, project_id: int, project: str, value: str) -> dict[str, int]:
    """Replace ``value`` with ``***`` in the rows of the project of every kind; the rows changed, by kind."""
    found = forms(value)
    needles, json_needles = found, json_forms(found)
    text, data = masker(found)
    counts = {}
    for field in repository.FIELDS:
        counts[field.kind] = await repository.mask_rows(
            conn, field, project_id, project, needles, json_needles, text, data
        )
    assert tuple(counts) == KINDS
    return counts


async def _queue_kg(job_queue, conn: AsyncConnection, project_id: int, project: str, user_id: int) -> int | None:
    """The build of the project's graph queued (or the one waiting), None when the project has no graph on the hub
    or the queue stayed busy."""
    configs = tables.kg_configs
    if (await conn.execute(select(configs.c.project_id).where(configs.c.project_id == project_id))).first() is None:
        return None
    try:
        build_id, _ = await queue_build(job_queue, conn, project_id, project, user_id)
    except QueueBusy:
        log.warning("kg build not queued after a scrub: the queue was busy", extra={"project": project})
        return None
    return build_id


async def start(
    engine: AsyncEngine, job_queue, sealer: Sealer, user: Principal, project: str, value: str
) -> SecretScrub:
    """SecretScrub ``value`` from ``project`` (see the module), and queue the scan of its transcripts."""
    register_secret(value)
    try:
        async with UnitOfWork(engine) as conn:
            access = await project_access(conn, user, project)
            need_admin(access)
            counts = await mask_project(conn, access.project_id, access.name, value)
            prefix = sha256_prefix(value)
            scrub_id = await repository.add(conn, access.project_id, user.user_id, prefix, counts)
            kg_build = await _queue_kg(job_queue, conn, access.project_id, access.name, user.user_id)
            await repository.seal(conn, scrub_id, sealer.seal(value, scrub_aad(scrub_id)), kg_build)
            await job_queue.defer(jobs.SECRET_SCRUB_SCAN, connection=conn, scrub_id=scrub_id)
            rows = " ".join(f"{kind}={n}" for kind, n in counts.items())
            await audit.record(
                conn,
                actor_id=user.user_id,
                token_id=user.token_id,
                action=audit.SECRET_SCRUB,
                target=f"{access.name} scrub={scrub_id} sha256={prefix} {rows} kg_build={kg_build or 'none'}",
                project_id=access.project_id,
            )
            row = await repository.get(conn, access.project_id, scrub_id)
    finally:
        unregister_secret(value)
    log.info("value scrubbed", extra={"project": access.name, "scrub": scrub_id, "sha256": prefix, **counts})
    return as_scrub(row)


async def show(engine: AsyncEngine, user: Principal, project: str, scrub_id: int) -> SecretScrub:
    """SecretScrub ``scrub_id`` of ``project``, for an admin of it; 404 when it has none of that id."""
    async with engine.connect() as conn:
        access = await project_access(conn, user, project)
        need_admin(access)
        row = await repository.get(conn, access.project_id, scrub_id)
    if row is None:
        raise HTTPException(404, NO_SCRUB.format(project=access.name, scrub_id=scrub_id))
    return as_scrub(row)


# The scan of the transcripts, a job of the hub's worker


def sessions_holding(store, parts: list, needles: list[bytes], scratch: Path | None) -> list[str]:
    """The sessions of ``parts`` (of ``repository.transcript_parts``) a line of whose transcripts holds a needle."""
    found: list[str] = []
    by_transcript: dict[tuple[str, int], list] = {}
    for part in parts:
        by_transcript.setdefault((part.session_id, part.transcript_id), []).append(part)
    for (session_id, _), held in by_transcript.items():
        if found and found[-1] == session_id:
            continue
        if any(needle in line for line in facet_job.raw_lines(store, held, scratch) for needle in needles):
            found.append(session_id)
    return found


async def scan(engine: AsyncEngine, store, sealer: Sealer | None, scrub_id: int, scratch: Path | None) -> dict:
    """Scan the transcripts of the project of scrub ``scrub_id`` for its value, and end the scan (see the module)."""
    async with engine.connect() as conn:
        row = await repository.get_any(conn, scrub_id)
    if row is None or row.state != "scanning":
        return {"scrub": scrub_id, "scanned": False}
    value = None
    try:
        if sealer is None:
            raise Unsealable("the hub has no EVO_HUB_SECRETS_KEY")
        value = sealer.open(Sealed(row.sealed, row.nonce, row.key_id), scrub_aad(scrub_id))
    except (Unsealable, TypeError) as exc:
        return await _end(engine, scrub_id, sessions=None, error=f"the value does not open: {exc}")
    register_secret(value)
    try:
        async with engine.connect() as conn:
            parts = await repository.transcript_parts(conn, row.project_id)
        if scratch is not None:
            scratch.mkdir(parents=True, exist_ok=True)
        found = forms(value)
        needles = [needle.encode() for needle in dict.fromkeys([*found, *json_forms(found)])]
        try:
            sessions = await asyncio.to_thread(sessions_holding, store, parts, needles, scratch)
        except facet_job.Unavailable as exc:
            return await _end(engine, scrub_id, sessions=None, error=scrub(str(exc)))
        return await _end(engine, scrub_id, sessions=sorted(sessions), error=None)
    finally:
        unregister_secret(value)


async def _end(engine: AsyncEngine, scrub_id: int, *, sessions: list[str] | None, error: str | None) -> dict:
    async with UnitOfWork(engine) as conn:
        if await repository.scanning(conn, scrub_id) is None:
            return {"scrub": scrub_id, "scanned": False}
        await repository.end_scan(conn, scrub_id, datetime.now(UTC), sessions=sessions, error=error)
    log.info("scrub scanned", extra={"scrub": scrub_id, "sessions": len(sessions or []), "failed": error is not None})
    return {"scrub": scrub_id, "scanned": True, "sessions": len(sessions or []), "failed": error is not None}
