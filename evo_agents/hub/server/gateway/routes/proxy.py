"""The hub's gateway route: a run's model calls on a provider account, relayed to the model gateway."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from evo_agents.hub.server.gateway.models.proxy import PASSED, RETURNED, Holder
from evo_agents.hub.server.gateway.service import proxy

router = APIRouter(prefix="/v1", include_in_schema=False)


def _token(request: Request) -> str | None:
    scheme, _, value = (request.headers.get("authorization") or "").strip().partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return (request.headers.get("x-api-key") or "").strip() or None


async def _holder(request: Request) -> Holder:
    state = request.app.state
    return await proxy.holder(state.engine, state.sealer, _token(request))


def _headers(request: Request) -> dict[str, str]:
    sent = {name: request.headers[name] for name in PASSED if name in request.headers}
    return {**sent, "accept-encoding": "identity"}


async def _relay(request: Request, holder: Holder, path: str, content: bytes) -> StreamingResponse:
    answer = await proxy.relay(request.app, holder, request.method, path, _headers(request), content)
    headers = {name: answer.headers[name] for name in RETURNED if name in answer.headers}
    return StreamingResponse(
        answer.aiter_bytes(), status_code=answer.status_code, headers=headers, background=BackgroundTask(answer.aclose)
    )


async def _call(request: Request, path: str) -> Response:
    holder = await _holder(request)
    content = await proxy.checked_body(request.app.state.engine, holder, await request.body())
    return await _relay(request, holder, path, content)


@router.post("/messages")
async def messages(request: Request) -> Response:
    return await _call(request, "/v1/messages")


@router.post("/chat/completions")
async def chat_completions(request: Request) -> Response:
    return await _call(request, "/v1/chat/completions")


@router.post("/responses")
async def responses(request: Request) -> Response:
    return await _call(request, "/v1/responses")


@router.get("/models")
async def models(request: Request) -> Response:
    """The gateway's models of the run's prefix."""
    holder = await _holder(request)
    answer = await _relay(request, holder, "/v1/models", b"")
    body = b"".join([chunk async for chunk in answer.body_iterator])  # pyright: ignore[reportArgumentType]
    if answer.background is not None:
        await answer.background()
    listed = proxy.listed_models(holder, answer.status_code, body)
    if listed is None:
        return Response(body, status_code=answer.status_code, media_type="application/json")
    return JSONResponse(listed)
