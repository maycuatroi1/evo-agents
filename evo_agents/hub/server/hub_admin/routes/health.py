"""The health endpoints, without sign-in: /v1/health, /v1/health/live and /v1/health/ready."""

from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import psycopg
import psycopg_pool
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import exc as sa_exc

from evo_agents import __version__
from evo_agents.hub import bus
from evo_agents.hub.db import schema_revision
from evo_agents.hub.server.health import Health, Live, build_fields, nightly_state
from evo_agents.hub.server.hub_admin.repository import reaper_pass
from evo_agents.hub.server.readiness import Ready

log = logging.getLogger(__name__)

HEALTH_TIMEOUT = 3.0
NO_STORE = {"Cache-Control": "no-store"}
REAPER_STALE = timedelta(minutes=5)

router = APIRouter(prefix="/v1", tags=["health"])


@router.get(
    "/health",
    response_model=Health,
    responses={503: {"model": Health, "description": "a component did not answer"}},
)
async def health(request: Request, response: Response):
    store = request.app.state.blobs
    r2 = asyncio.ensure_future(store.status()) if store is not None else None
    gateway = getattr(request.app.state, "gateway", None)
    gateway_up = asyncio.ensure_future(gateway.healthy()) if gateway is not None else None
    config = getattr(request.app.state, "config", None)
    broker_url = getattr(config, "broker_url", None)
    broker = asyncio.ensure_future(bus.check(broker_url)) if broker_url is not None else None
    shared = getattr(request.app.state, "cache", None)
    cached = asyncio.ensure_future(shared.check()) if shared is not None else None
    state = request.app.state
    heartbeat_engine = getattr(state, "heartbeat_engine", None)
    beats = asyncio.ensure_future(_heartbeat_revision(state)) if heartbeat_engine else None
    reaped = asyncio.ensure_future(_reaper(state.engine))
    built = asyncio.ensure_future(_build(state.engine))
    schema, db = await _revision(state.engine, "database")
    heartbeat_db = db if beats is None else (await beats)[1]
    r2_status = "unconfigured" if r2 is None else await r2
    if r2_status == "unavailable":
        log.warning("health check failed: blob store unavailable", extra={"bucket": store.bucket})
    gateway_status = "off" if gateway_up is None else "ok" if await gateway_up else "error"
    if gateway_status == "error":
        log.warning("health check failed: model gateway unavailable", extra={"url": gateway.url})
    broker_status = "off" if broker is None else await broker
    cache_status = "off" if cached is None else await cached
    last_pass, reaper_stale = await reaped
    statuses = (("db", db), ("heartbeat_db", heartbeat_db), ("r2", r2_status), ("gateway", gateway_status))
    failed = [name for name, status in statuses if status in ("unavailable", "error")]
    if reaper_stale and db == "ok":
        failed.append("reaper")
    body = Health(
        status="unavailable" if failed else "ok",
        version=__version__,
        schema=schema,
        db=db,
        heartbeat_db=heartbeat_db,
        r2=r2_status,
        gateway=gateway_status,
        broker=cast(Literal["ok", "error", "off"], broker_status),
        cache=cache_status,
        failed=failed,
        pools=_pools(state),
        reaper_last_pass_at=last_pass,
        disk_free_gb=await asyncio.to_thread(_disk_free_gb, config),
        **(await built),
    )
    if failed:
        return JSONResponse(body.model_dump(mode="json", by_alias=True), status_code=503, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return body


async def _revision(engine, what: str) -> tuple[str | None, Literal["ok", "unavailable"]]:
    try:
        return await schema_revision(engine, HEALTH_TIMEOUT), "ok"
    except (psycopg.Error, sa_exc.DBAPIError, OSError, TimeoutError) as exc:  # PoolTimeout arrives as a DBAPIError
        log.warning(f"health check failed: {what} unavailable", extra={"error": type(exc).__name__})
        return None, "unavailable"


def _saturated(pool) -> bool:
    stats = pool.get_stats()
    return stats.get("pool_available", 0) == 0 and stats.get("pool_size", 0) >= pool.max_size


async def _heartbeat_revision(state) -> tuple[str | None, Literal["ok", "busy", "unavailable"]]:
    pool = state.heartbeat_pool
    if _saturated(pool):
        return None, "busy"
    try:
        return await schema_revision(state.heartbeat_engine, HEALTH_TIMEOUT), "ok"
    except Exception as exc:
        # a timeout is busy only when the pool shows every connection held; otherwise it cannot be told from a lost link
        if isinstance(getattr(exc, "orig", exc), (psycopg_pool.PoolTimeout, TimeoutError)) and _saturated(pool):
            return None, "busy"
        log.warning("health check failed: heartbeat pool unavailable", extra={"error": type(exc).__name__})
        return None, "unavailable"


async def _reaper(engine) -> tuple[datetime | None, bool]:
    try:
        at, queued = await reaper_pass.last_pass(engine, HEALTH_TIMEOUT)
    except (psycopg.Error, sa_exc.DBAPIError, OSError, TimeoutError) as exc:
        log.warning("health check: the reaper's last pass was not read", extra={"error": type(exc).__name__})
        return None, False
    stale = at is None if queued else False
    if at is not None:
        stale = datetime.now(UTC) - at > REAPER_STALE
    if stale:
        log.warning("health check failed: the reaper has not passed lately", extra={"last_pass_at": str(at)})
    return at, stale


def _disk_free_gb(config) -> float | None:
    if config is None:
        return None
    try:
        return round(shutil.disk_usage(config.data_dir).free / 1024**3, 1)
    except OSError as exc:
        log.warning("health check: the drive's free space was not read", extra={"error": type(exc).__name__})
        return None


async def _build(engine) -> dict:

    async def read():
        async with engine.connect() as conn:
            return await nightly_state(conn)

    try:
        row = await asyncio.wait_for(read(), HEALTH_TIMEOUT)
    except (psycopg.Error, sa_exc.DBAPIError, OSError, TimeoutError) as exc:
        log.warning("health check: nightly was not read", extra={"error": type(exc).__name__})
        row = None
    return build_fields(row)


def _pools(state) -> dict[str, dict[str, int]]:
    found = {}
    for name, attr in (("api", "pool"), ("heartbeat", "heartbeat_pool")):
        pool = getattr(state, attr, None)
        if pool is None:
            continue
        stats = pool.get_stats()
        found[name] = {
            "max": pool.max_size,
            "size": stats.get("pool_size", 0),
            "available": stats.get("pool_available", 0),
            "waiting": stats.get("requests_waiting", 0),
        }
    return found


@router.get("/health/live", response_model=Live)
async def live(response: Response) -> Live:
    response.headers.update(NO_STORE)
    return Live(status="ok")


@router.get(
    "/health/ready",
    response_model=Ready,
    responses={503: {"model": Ready, "description": "starting (opening, or warming its graphs) or draining"}},
)
async def ready(request: Request, response: Response):
    """200 once the api opened and warmed its graphs, whatever Postgres or R2 do after; 503 before, and once drained."""
    readiness = getattr(request.app.state, "readiness", None)
    body = readiness.body() if readiness is not None else Ready(status="starting", kg_warmed=0, kg_pending=0)
    if body.status != "ready":
        return JSONResponse(body.model_dump(mode="json"), status_code=503, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return body
