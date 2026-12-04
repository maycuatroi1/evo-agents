"""The api's side of the KG serving process (``evo_agents.hub.server.kg.routes.serving``): with EVO_HUB_KG_SERVE_URL
set, ``tool_result`` decides each kg_* read as it always does and forwards it (``evo_agents.hub.kg.serve.wire.Call``)
instead of reading a snapshot in the api. The phases kg-serve timed join the call's (``call_timing``), with ``serve``:
the round trip to kg-serve less what it timed."""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import HTTPException

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.kg.serve.wire import SECRET_HEADER, Call
from evo_agents.kg import call_timing

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(120.0, connect=5.0)  # a call waits for kg-serve as long as an agent's MCP call waits


class KgServe:
    """The client of kg-serve at ``url``, sending ``secret`` with each call."""

    def __init__(self, url: str, secret: str, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(
            base_url=url, headers={SECRET_HEADER: secret}, timeout=TIMEOUT, transport=transport
        )

    @classmethod
    def of(cls, config: HubConfig) -> KgServe | None:
        """The client of ``config``'s kg-serve; None when the api answers kg_* calls itself."""
        if config.kg_serve_url is None or config.kg_serve_secret is None:
            return None
        return cls(config.kg_serve_url, config.kg_serve_secret)

    async def call(self, call: Call) -> dict:
        """``call``'s tool result; HTTPException 503 when kg-serve cannot answer, with its reason when it gave one."""
        began = time.perf_counter()
        body = await self._post("/v1/call", call.to_json())
        timed = call_timing.current()
        if timed is not None:
            phases = body.get("timing_ms") or {}
            for name, ms in phases.items():
                timed.add(name, ms / 1000)
            remote = sum(phases.get(name, 0.0) for name in _TOP) / 1000
            timed.add("serve", time.perf_counter() - began - remote)
        return body["result"]

    async def more(self, owner: tuple, sink: str, audience: frozenset[str], arguments: dict) -> dict:
        """kg_more of a handle kg-serve gave ``owner``, read through ``sink`` with ``audience``."""
        body = {"owner": list(owner), "sink": sink, "audience": sorted(audience), "arguments": arguments}
        return (await self._post("/v1/more", body))["result"]

    async def _post(self, path: str, body: dict) -> dict:
        try:
            response = await self._client.post(path, json=body)
        except httpx.HTTPError as exc:
            log.warning("kg-serve unreachable", extra={"path": path, "error": type(exc).__name__})
            raise HTTPException(503, "the hub's knowledge graph service is unavailable; try again shortly") from None
        if response.status_code == 503:
            raise HTTPException(503, _detail(response))
        if response.status_code != 200:
            log.error("kg-serve refused a call", extra={"path": path, "status": response.status_code})
            raise HTTPException(503, "the hub's knowledge graph service refused the call")
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()


# the phases kg-serve times one after the other on its loop: the round trip less their sum is ``serve``
_TOP = frozenset({"branch", "snapshot", "queue", "thread", "resume"})


def _detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail"))
    except ValueError:
        return "the hub's knowledge graph service is unavailable; try again shortly"
