"""The KG serving process, ``evo-agents hub kg-serve`` (plan kg-search-fast-under-load, the kg-serve service of
deploy/hub/docker-compose.yml): it holds the projects' snapshots in its own memory and answers the kg_* calls the api
forwards to it, so a load of a whole graph or the apply of a build's changes takes neither the api's memory nor its
event loop.

The api decides each read (``evo_agents.hub.kg.serve.wire``): the caller's grant, the project's builds, the reader's
audience and ceiling, the search settings and the named graph. This process takes a call only with the shared secret
(EVO_HUB_KG_SERVE_SECRET), reads its snapshot under the ceiling it was given, and answers with the tool result and the
phases it timed. It keeps the kg_more handles of what it answered (``Handles``), and answers kg_more of them.

Routes: GET /v1/health/live (whether it serves), GET /v1/health/ready (the container's healthcheck: 503 until it warmed
the graphs the kg-serve before it held, or WARM_DEADLINE passed, and once drained; ``evo_agents.hub.server.readiness``),
POST /v1/call (one kg_* call), POST /v1/more (kg_more of a handle it gave)."""

from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.db import make_engine, open_pool
from evo_agents.hub.kg.serve import pool as kg_pool
from evo_agents.hub.kg.serve import snapshots as kg_snapshots
from evo_agents.hub.kg.serve.graph import GraphUnavailable, Handles, ReadScope
from evo_agents.hub.kg.serve.wire import SECRET_HEADER, Call, WireError
from evo_agents.hub.server import listen, readiness
from evo_agents.hub.server.kg.service.tools import on_branch, snapshot_view
from evo_agents.kg import call_timing, pacing
from evo_agents.kg.call_timing import phase
from evo_agents.kg.serve.core import Session

log = logging.getLogger(__name__)


def create_serving_app(config: HubConfig) -> FastAPI:
    """The app of ``hub kg-serve`` on ``config``: EVO_HUB_KG_SERVE_SECRET must be set, or every call is refused."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = await open_pool(config)
        app.state.engine = make_engine(pool)
        app.state.listener = listen.Listener(config.dsn, config.broker_url)
        app.state.kg_snapshots = kg_snapshots.SnapshotCoordinator(
            listener=app.state.listener, cache_dir=config.kg_snapshot_dir, warm_bytes=config.kg_warm_bytes
        )
        app.state.kg_handles = Handles()
        app.state.kg_snapshots.serve(app.state.engine)
        app.state.readiness = readiness.Readiness()
        # without the secret no call comes: nothing to hold. Else the projects the kg-serve before it held, or the one
        # searched most, from their files when the directory keeps them
        warm = app.state.kg_snapshots.warm() if config.kg_serve_secret is not None else None
        app.state.readiness.open(app.state.kg_snapshots, warm, kg_snapshots.WARM_DEADLINE)
        pacing.free_aside(kg_snapshots.requests_waiting)
        pacing.serve_switching()
        log.info(
            "kg-serve ready",
            extra={"snapshot_dir": str(config.kg_snapshot_dir) if config.kg_snapshot_dir else None},
        )
        try:
            yield
        finally:
            await app.state.readiness.close()
            await app.state.listener.close()
            await app.state.kg_snapshots.close()
            await app.state.engine.dispose()
            await pool.close()

    app = FastAPI(title="evo-hub kg-serve", lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
    secret = config.kg_serve_secret

    def admitted(request: Request) -> None:
        given = request.headers.get(SECRET_HEADER, "")
        if secret is None or not hmac.compare_digest(given.encode(), secret.encode()):
            raise HTTPException(401, "kg-serve takes calls from the hub's api alone")

    @app.get("/v1/health/live")
    async def live() -> dict:
        return {"ok": True}

    @app.get("/v1/health/ready")
    async def ready(request: Request):
        body = request.app.state.readiness.body()
        return JSONResponse(body.model_dump(mode="json"), status_code=200 if body.status == "ready" else 503)

    @app.post("/v1/call")
    async def call(request: Request):
        admitted(request)
        try:
            found = Call.of(await request.json())
        except (WireError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None
        with call_timing.timing() as timed:
            try:
                result = await answer(request.app.state, found)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            return {"result": result, "timing_ms": timed.ms(total=False)}

    @app.post("/v1/more")
    async def more(request: Request):
        admitted(request)
        body = await request.json()
        try:
            owner, sink, audience, arguments = (
                tuple(body["owner"]),
                str(body["sink"]),
                frozenset(body["audience"]),
                dict(body["arguments"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(400, f"not a kg_more call: {type(exc).__name__}") from None
        session = Session(None, sink)
        session.audience = audience
        return {"result": request.app.state.kg_handles.call(session, owner, "kg_more", arguments)}

    return app


async def answer(state, call: Call) -> dict:
    """``call`` answered from the snapshot this process holds, as ``tool_result`` answers it in the api; HTTPException
    503 while the project's first snapshot loads or when none can be read."""
    with phase("branch"):
        arguments, branch = await on_branch(state, call.project_id, {**call.arguments, "branch": call.branch})
    if isinstance(branch, str):
        return {"content": [{"type": "text", "text": branch}], "isError": True}
    ceiling = call.ceiling
    with phase("snapshot"):
        if isinstance(branch, kg_snapshots.Held):
            snapshot = branch.view(ceiling.audience if ceiling is not None else frozenset()), call.graphs[0]
        else:
            snapshot = await snapshot_view(state, call.project_id, call.graphs, ceiling)
    try:
        with pacing.pacing(busy=kg_snapshots.requests_waiting):
            scope = ReadScope(call.project, call.policy, ceiling, call.sink, call.graphs, snapshot)
            return await kg_pool.run(
                scope.answer,
                state.kg_handles,
                call.owner,
                call.tool,
                arguments,
                call.explore,
                call.tuning,
                call.whole,
                call.named,
            )
    except GraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
