"""Health endpoints, both without sign-in.

``/v1/health`` reports the package version and the schema revision read from Postgres, and the blob store (R2)
after a HeadBucket on its bucket. It answers 503 naming the component that failed when Postgres does not answer
within HEALTH_TIMEOUT or the bucket does not answer; both are checked at the same time. A hub without the
EVO_HUB_S3_* variables reports ``r2: unconfigured`` and stays healthy, as it was configured. ``gateway`` is the model
gateway (``gateway.client.omniroute``): ``off`` without EVO_HUB_GATEWAY_SECRET, else ``ok`` when its health check answers and
``error``, which fails the check, when it does not. ``broker`` is the event bus (``evo_agents.hub.bus``): ``off``
without EVO_HUB_BROKER_URL, else ``ok`` when the broker takes a connection and ``error`` when it does not, which leaves
the status ``ok``: the hub still delivers through Postgres and its jobs. ``cache`` is the shared cache
(``evo_agents.hub.cache``): ``off`` without EVO_HUB_REDIS_URL, each process keeping its own, else ``ok`` when Redis
answers a PING and ``error`` when it does not, which leaves the status ``ok`` too: the hub reads Postgres instead.
``heartbeat_db`` is the same check on the api's pool of the workers' heartbeats and claims (``db.HEARTBEAT_PATHS``),
and fails the status as ``db`` does: workers that cannot reach it hold no run. ``pools`` gives, for the main pool
(``api``) and the heartbeat pool (``heartbeat``), its largest size, the connections it holds, those free and the
requests waiting for one: a main pool with none free and requests waiting beside a heartbeat pool that serves is a
heavy request holding the main one.
``reaper_last_pass_at`` is when the newest pass of the reaper (the job hub.recover_runs, every minute) that succeeded
ended (``repository.reaper_pass``): one older than REAPER_STALE, or none while the hub's worker has queued the job,
fails the status as ``reaper``, since a hub whose reaper stopped ends no run past its timeout and no run whose lease
ran out. A hub whose worker never queued it (a new database) reports null and stays healthy.
``/v1/health/live``
only says the process serves requests: it is the container healthcheck, and a database or R2 outage must not
get the container restarted.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import psycopg
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import exc as sa_exc

from evo_agents import __version__
from evo_agents.hub import bus
from evo_agents.hub.db import schema_revision
from evo_agents.hub.server.hub_admin.repository import reaper_pass

log = logging.getLogger(__name__)

HEALTH_TIMEOUT = 3.0  # seconds for the database to hand out a connection and answer
NO_STORE = {"Cache-Control": "no-store"}
REAPER_STALE = timedelta(minutes=5)  # a reaper whose newest pass is older than this has stopped: the status fails

router = APIRouter(prefix="/v1", tags=["health"])


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    version: str = Field(description="evo-agents package version")
    schema_revision: str | None = Field(alias="schema", description="Alembic revision applied to the database")
    db: Literal["ok", "unavailable"]
    heartbeat_db: Literal["ok", "unavailable"] = Field(
        description="the same check on the pool of the workers' heartbeats and claims"
    )
    r2: Literal["ok", "unavailable", "unconfigured"] = Field(description="the blob store, by a HeadBucket")
    gateway: Literal["ok", "error", "off"] = Field(description="the model gateway, by its health check")
    broker: Literal["ok", "error", "off"] = Field(
        description="the event bus's broker, by a connection; its error leaves the status ok"
    )
    cache: Literal["ok", "error", "off"] = Field(
        description="the shared cache's Redis, by a PING; its error leaves the status ok"
    )
    failed: list[str] = Field(default_factory=list, description="components that did not answer")
    pools: dict[str, dict[str, int]] = Field(
        default_factory=dict,
        description="per pool (api, heartbeat): max, size (connections held), available, waiting (requests)",
    )
    reaper_last_pass_at: datetime | None = Field(
        default=None,
        description="when the newest pass of the reaper (job hub.recover_runs) that succeeded ended; older than 5 "
        "minutes fails the status as reaper",
    )


class Live(BaseModel):
    status: Literal["ok"]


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
    beats = asyncio.ensure_future(_revision(heartbeat_engine, "heartbeat pool")) if heartbeat_engine else None
    reaped = asyncio.ensure_future(_reaper(state.engine))
    schema, db = await _revision(state.engine, "database")
    heartbeat_db = db if beats is None else (await beats)[1]
    r2_status = "unconfigured" if r2 is None else await r2
    if r2_status == "unavailable":
        log.warning("health check failed: blob store unavailable", extra={"bucket": store.bucket})
    gateway_status = "off" if gateway_up is None else "ok" if await gateway_up else "error"
    if gateway_status == "error":
        log.warning("health check failed: model gateway unavailable", extra={"url": gateway.url})
    broker_status = "off" if broker is None else await broker  # an error is logged, and fails nothing
    cache_status = "off" if cached is None else await cached  # ...and so is the cache's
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
    )
    if failed:
        return JSONResponse(body.model_dump(mode="json", by_alias=True), status_code=503, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return body


async def _revision(engine, what: str) -> tuple[str | None, Literal["ok", "unavailable"]]:
    """The schema revision read through ``engine`` and ``ok``, or None and ``unavailable`` when its pool or Postgres
    does not answer in time."""
    try:
        return await schema_revision(engine, HEALTH_TIMEOUT), "ok"
    except (psycopg.Error, sa_exc.DBAPIError, OSError, TimeoutError) as exc:  # PoolTimeout arrives as a DBAPIError
        log.warning(f"health check failed: {what} unavailable", extra={"error": type(exc).__name__})
        return None, "unavailable"


async def _reaper(engine) -> tuple[datetime | None, bool]:
    """(when the reaper's newest pass ended, whether it is stale): stale when that pass is older than REAPER_STALE,
    or when there is none while the hub's worker has queued the job. A read that fails is logged and fails nothing,
    as the database's own check says whether Postgres answers."""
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


def _pools(state) -> dict[str, dict[str, int]]:
    """The figures of the api's pools, those it opened."""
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
