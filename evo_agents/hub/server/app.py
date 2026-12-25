"""The hub's FastAPI application: its lifespan, middleware and routes."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware

from evo_agents import __version__
from evo_agents.hub import cache, wake
from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.db import holder, make_engine, open_pool
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.serve import coordinator as kg_coordinator
from evo_agents.hub.kg.serve.graph import Handles
from evo_agents.hub.kg.serve.process import KgProcess
from evo_agents.hub.kg.store.files import GraphFiles
from evo_agents.hub.log import redact_dsn, scrub_data
from evo_agents.hub.migrate import migrate
from evo_agents.hub.plugin.calls import PluginHostClient
from evo_agents.hub.server import errors, readiness, routers, security
from evo_agents.hub.server.credentials.models.sealing import CURRENT as sealer
from evo_agents.hub.server.cron.service.fire import (
    cron_pass as cron_pass,
)
from evo_agents.hub.server.forge.client.github import GitHub
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.gateway.service import sync as gateway_sync
from evo_agents.hub.server.hub_admin.service.settings import FeatureGate
from evo_agents.hub.server.hub_runtime.core import take_turn as hub_turn  # noqa: F401
from evo_agents.hub.server.kg.repository.entity_key import find as entity_key  # noqa: F401
from evo_agents.hub.server.kg.service import held_reads
from evo_agents.hub.server.loop.tick import tick as loop_tick  # noqa: F401
from evo_agents.hub.server.memories.service.upkeep import upkeep as memory_upkeep  # noqa: F401
from evo_agents.hub.server.plugins.routes.bridge import bridge_gate
from evo_agents.hub.server.releases.service.check import release_pass as release_pass
from evo_agents.hub.server.security import Authenticate
from evo_agents.hub.server.srs.service.acceptance import record_step_proofs as srs_proofs  # noqa: F401
from evo_agents.hub.server.systems.routes import traces as system_trace_views
from evo_agents.kg import pacing
from evo_agents.plugins.signing import default_sigstore

log = logging.getLogger(__name__)

STALL_LOG_SECONDS = 1.0
QUIET_PATHS = frozenset({"/v1/health", "/v1/health/live", "/v1/health/ready"})
GZIP_SKIP_PREFIXES = ("/mcp", "/v1/gateway", "/v1/blobs")
GZIP_EXCLUDED_TYPES = (*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream")
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")


class ApiGZip:
    def __init__(self, app):
        self.app = app
        self._gzip = GZipMiddleware(app, minimum_size=1000, compresslevel=6, exclude_content_types=GZIP_EXCLUDED_TYPES)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not path or path.startswith(GZIP_SKIP_PREFIXES) or path.endswith("/stream"):
            await self.app(scope, receive, send)
            return
        await self._gzip(scope, receive, send)


class RequestContext:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = given if _REQUEST_ID.fullmatch(given) else uuid.uuid4().hex
        started = time.perf_counter()
        scope.setdefault("state", {}).update(request_id=request_id, started=started)
        status = 500
        held_by = holder.set(f"{scope['method']} {scope['path']}")
        sealing = sealer.set(getattr(getattr(scope.get("app"), "state", None), "sealer", None))

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message).append("X-Request-ID", request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            holder.reset(held_by)
            sealer.reset(sealing)
            level = logging.DEBUG if scope["path"] in QUIET_PATHS and status < 500 else logging.INFO
            log.log(
                level,
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "route": errors.route_name(scope),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "request_id": request_id,
                },
            )


def create_app(config: HubConfig) -> FastAPI:
    app = FastAPI(
        title="evo-agents hub",
        version=__version__,
        openapi_url="/v1/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=_lifespan(config),
        dependencies=[Depends(bridge_gate)],
    )
    app.state.config = config
    app.add_middleware(FeatureGate)  # added first, so it runs after Authenticate and sees the caller
    app.add_middleware(Authenticate)
    from evo_agents.hub.server.mcp import core as mcp

    app.state.mcp = mcp.mount(app, config)  # McpGate runs before Authenticate, which leaves /mcp alone
    app.add_middleware(ApiGZip)
    app.add_middleware(RequestContext)  # added last, so it runs first: refusals get a request id and an access line
    errors.install(app)
    _include(app, routers.EARLY)
    _run_state(app, config)
    from evo_agents.hub.server.plugins.routes import extension as plugin_routes

    app.state.core_plugins = plugin_routes.include(app)

    _include(app, routers.LATE)
    _websocket_state(app)
    from evo_agents.hub.server.credentials.models.sealing import Sealer

    app.state.sealer = Sealer.from_config(config)
    app.state.hub_version, app.state.plugin_sigstore, app.state.plugin_host = (
        __version__,
        default_sigstore(),
        PluginHostClient(config.plugin_host_url, config.plugin_host_token),
    )
    return app


def _lifespan(config: HubConfig):

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = await _open(app, config)
        try:
            async with app.state.mcp.session_manager.run():  # a mounted app's own lifespan does not run
                yield
        finally:
            await _close(app, pool)

    return lifespan


async def _open(app: FastAPI, config: HubConfig):
    target = redact_dsn(config.dsn)
    log.info(
        "hub starting",
        extra={
            "version": __version__,
            "db": target,
            "data_dir": str(config.data_dir),
            "pool": {"min": config.pool_min_size, "max": config.pool_max_size, "timeout_s": config.pool_timeout},
            "heartbeat_pool": {"max": config.heartbeat_pool_size},
        },
    )
    github_app = curator_app = pool = None
    try:
        github_app = GitHubApp.from_config(config)
        curator_app = GitHubApp.from_config(config, curator=True)
        config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        result = await asyncio.to_thread(migrate, config.dsn)
        pool = await open_pool(config)
        heartbeat_pool = await open_pool(config, heartbeat=True)
    except Exception as exc:
        log.error("hub cannot start", extra={"db": target, "error": f"{type(exc).__name__}: {exc}"})
        if pool is not None:
            await pool.close()
        for opened in (github_app, curator_app):
            if opened is not None:
                await opened.aclose()
        raise
    app.state.pool, app.state.engine = pool, make_engine(pool)  # the engine is disposed of before the pool closes
    app.state.heartbeat_pool, app.state.heartbeat_engine = heartbeat_pool, make_engine(heartbeat_pool)
    app.state.github = GitHub(config)
    app.state.github_app = github_app
    app.state.curator_app = curator_app
    app.state.blobs = BlobStore.from_config(config)
    app.state.jobs = await JobQueue.open(pool)
    app.state.kg_handles = Handles()
    app.state.kg_heads.serve(app.state.engine)
    warm = app.state.kg_heads.warm()
    pacing.serve_switching()  # a kg read beside a busy thread gets the GIL back within 1 ms, not 5
    if app.state.blobs is None:
        log.warning(
            "blob store not configured: the blob routes answer 503",
            extra={"missing": config.blob_store_missing()},
        )
    await _check_plugins(app, config)
    await security.bind_admins(app.state.engine, config.admins)
    app.state.gateway_run = await gateway_sync.start(app, config)
    app.state.loop_watch = asyncio.get_running_loop().create_task(_watch_loop(), name="loop-watch")
    app.state.readiness.open(app.state.kg_heads, warm, kg_coordinator.WARM_DEADLINE)
    log.info(
        "hub ready",
        extra={
            "schema": ",".join(result.after),
            "applied": list(result.applied),
            "admins": len(config.admins),
            "device_login": bool(config.github_client_id),
            "web_login_missing": config.web_login_missing(),
            "blob_bucket": config.s3_bucket,
            "credentials_missing": config.credentials_missing(),
            "github_app_missing": config.github_app_missing(),
            "curator_app_missing": config.curator_app_missing(),
            "telegram_missing": config.telegram_missing(),
            "plugin_publishers": [publisher.id for publisher in config.plugin_publishers],
            "plugin_host_missing": config.plugin_host_missing(),
            "gateway_missing": config.gateway_missing(),
        },
    )
    return pool


def serve(config) -> None:
    import sys

    import uvicorn

    app = config.app

    class Server(uvicorn.Server):
        def handle_exit(self, sig, frame) -> None:
            wakeups = getattr(app.state, "run_wakeups", None)
            loop = getattr(self, "_loop", None)
            if wakeups is not None and loop is not None:
                loop.call_soon_threadsafe(wakeups.drain)
            super().handle_exit(sig, frame)

        async def serve(self, sockets=None) -> None:
            self._loop = asyncio.get_running_loop()
            await super().serve(sockets)

    server = Server(config)
    server.run()
    if not server.started:
        sys.exit(3)


async def _watch_loop(tick: float = 0.5) -> None:
    loop = asyncio.get_running_loop()
    while True:
        started = loop.time()
        await asyncio.sleep(tick)
        late = loop.time() - started - tick
        if late >= STALL_LOG_SECONDS:
            log.warning("event loop stalled", extra={"stalled_ms": round(late * 1000, 1)})


async def _close(app: FastAPI, pool) -> None:
    await app.state.readiness.close()
    app.state.loop_watch.cancel()
    await app.state.terminals.close_all()
    await app.state.browser_views.close_all()
    await app.state.listener.close()
    await app.state.kg_heads.close()
    await app.state.cache.close()
    await wake.close()
    await app.state.github.aclose()
    for opened in (app.state.gateway_run, app.state.github_app, app.state.curator_app, app.state.plugin_host):
        if opened is not None:
            await opened.aclose()
    if app.state.blobs is not None:
        app.state.blobs.close()
    await app.state.engine.dispose()
    await app.state.heartbeat_engine.dispose()
    await app.state.heartbeat_pool.close()
    await pool.close()
    log.info("hub stopped, connection pool closed")


def _include(app: FastAPI, groups) -> None:
    for group in groups:
        for router in group():
            app.include_router(router)


def _run_state(app: FastAPI, config: HubConfig) -> None:
    from evo_agents.hub.server import listen
    from evo_agents.hub.server.chats.service.events import ChatStreams
    from evo_agents.hub.server.runs.service.claims import RunWakeups
    from evo_agents.hub.server.runs.service.streams import RunStreams
    from evo_agents.hub.server.workers.service.codes import RefusalLimit

    app.state.listener = listen.Listener(config.dsn, config.broker_url)
    app.state.run_wakeups = RunWakeups(app.state.listener)
    app.state.run_streams, app.state.chat_streams = (
        RunStreams(app.state.listener),
        ChatStreams(app.state.listener),
    )
    app.state.trace_streams = system_trace_views.TraceStreams(app.state.listener)
    app.state.kg_process = KgProcess() if config.kg_process else None
    app.state.kg_heads = kg_coordinator.FileCoordinator(
        listener=app.state.listener,
        files=GraphFiles(config.kg_files),
        packer=kg_coordinator.PackProcess.of(config),
        warm_bytes=config.kg_warm_bytes,
        process=app.state.kg_process,
    )
    app.state.readiness = readiness.Readiness()
    app.state.cache = cache.Cache(config.redis_url, listener=app.state.listener)
    app.state.held_reads = app.state.kg_held_reads = held_reads.held(app.state.listener)
    app.state.join_refusals = RefusalLimit()
    app.state.join_limit = cache.Window(app.state.cache, "join", app.state.join_refusals)


def _websocket_state(app: FastAPI) -> None:
    from evo_agents.hub.server.browser.service.view import BrowserViews
    from evo_agents.hub.server.runs.routes import terminal

    app.state.terminals = terminal.Terminals()
    app.state.browser_views = BrowserViews()


async def _check_plugins(app: FastAPI, config: HubConfig) -> None:
    from evo_agents.hub.server.plugins.service.startup import disable_incompatible, register_core_plugins

    try:
        await register_core_plugins(app.state.engine, app.state.core_plugins.plugins)
        await disable_incompatible(app.state.engine, config.admins, app.state.hub_version)
    except Exception:
        log.exception("cannot check the installed plugins against this release; the hub serves on")


# Sentry may not carry the body (pairing codes, GitHub tokens) or the query string (OAuth code and state).
REQUEST_LEFT_OUT = ("data", "query_string")


def _scrub_event(event, hint):
    request = event.get("request") if isinstance(event, dict) else None
    if isinstance(request, dict):
        for key in REQUEST_LEFT_OUT:
            request.pop(key, None)
    return scrub_data(event)


def init_sentry(config: HubConfig) -> bool:
    if not config.sentry_dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=config.sentry_dsn,
        release=f"evo-agents@{__version__}",
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        before_send=_scrub_event,
        before_breadcrumb=_scrub_event,
    )
    log.info("sentry enabled")
    return True
