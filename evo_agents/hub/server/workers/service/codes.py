"""How the hub keeps a pairing code (its HMAC under the session secret, 503 without one) and counts the joins it
refuses per client address (``RefusalLimit``)."""

from __future__ import annotations

import time

from fastapi import HTTPException, Request

from evo_agents.hub import cache
from evo_agents.hub.server.security import keyed_digest
from evo_agents.hub.server.workers.models.codes import (
    JOIN_REFUSALS,
    JOIN_WINDOW_SECONDS,
    MAX_JOIN_CLIENTS,
    NO_SECRET,
    PAIRING_PURPOSE,
)


def code_hash(secret: str, code: str) -> str:
    return keyed_digest(secret, PAIRING_PURPOSE, code)


def pairing_secret(request: Request) -> str:
    secret = request.app.state.config.session_secret
    if not secret:
        raise HTTPException(503, NO_SECRET)
    return secret


class RefusalLimit(cache.LocalWindow):
    def __init__(
        self,
        limit: int = JOIN_REFUSALS,
        window: float = JOIN_WINDOW_SECONDS,
        max_clients: int = MAX_JOIN_CLIENTS,
        clock=time.monotonic,
    ):
        super().__init__(limit, window, max_clients, clock)

    def refuse(self, client: str) -> None:
        self.hit(client)


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"
