"""What the relayed websockets of the hub, the web terminal and the browser view (``browser.service.view``), share:
closing a socket that may be gone, the origin a browser sends, and the worker's token its end carries."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from evo_agents.hub import terminal as frames
from evo_agents.hub.server.runs.models.terminal import Refusal
from evo_agents.hub.server.security import JOIN_HINT, PREFIXES, WORKER

DEFAULT_PORTS = {"http": 80, "https": 443}
SOCKET_ERRORS = (WebSocketDisconnect, RuntimeError, OSError)  # a socket that went away while being written to


async def close(websocket: WebSocket, code: int, reason: str) -> None:
    """Close ``websocket`` unless it is closed already."""
    if websocket.application_state == WebSocketState.DISCONNECTED:
        return
    try:
        await websocket.close(code, frames.close_reason(reason))
    except SOCKET_ERRORS:
        pass


def origin_of(url: str | None) -> str | None:
    """``url`` as a browser writes its origin, scheme://host[:port] in lower case without a default port."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if not parts.scheme or not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return f"{scheme}://{host}" if port in (None, DEFAULT_PORTS.get(scheme)) else f"{scheme}://{host}:{port}"


def bearer(websocket: WebSocket) -> str:
    authorization = websocket.headers.get("authorization")
    if authorization is None:
        raise Refusal(frames.CLOSE_UNAUTHENTICATED, f"a worker token is required: {JOIN_HINT}")
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise Refusal(frames.CLOSE_UNAUTHENTICATED, f"the Authorization header must be `Bearer <token>`: {JOIN_HINT}")
    token = token.strip()
    if not token.startswith(PREFIXES[WORKER]):
        raise Refusal(frames.CLOSE_FORBIDDEN, f"the worker's end takes a worker token (evw_...): {JOIN_HINT}")
    return token
