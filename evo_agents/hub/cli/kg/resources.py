"""The gateways of the ``hub kg`` commands to a project's graph API on the hub."""

from __future__ import annotations

from typing import Any

from evo_agents.clikit import Arg
from evo_agents.hub.api.kg import KgCollection
from evo_agents.hub.cli.base import call_object

KG_PROJECT = Arg("--project", required=True, help="project name on the hub")
SINK = Arg("--sink", help="sink whose clearance applies (default: the agent session's)")


class KgResource(KgCollection):
    body_always = True

    def object(self, method: str, *parts: Any, body: dict | None = None, **query: Any) -> dict:
        return call_object(self.hub, method, self.path(*parts, **query), body)


class KgTools(KgResource):
    collection = "tools"

    def invoke(self, tool: str, arguments: dict | None = None, sink: str | None = None) -> dict:
        body = {"arguments": arguments or {}, **({"sink": sink} if sink else {})}
        return self.object("POST", tool, body=body)

    def status(self, sink: str | None = None) -> tuple[dict, str | None]:
        body = {"arguments": {}, **({"sink": sink} if sink else {})}
        found = self.call("POST", "kg_status", body=body)
        if found.get("isError"):
            text = " ".join(block.get("text", "") for block in found.get("content", []))
            return {}, text.removeprefix("error: ") or "the hub refused kg_status"
        return found.get("structuredContent") or {}, None


class GraphUnread(Exception):
    pass


def unread(exc: Exception) -> int | None:
    if not isinstance(exc, GraphUnread):
        return None
    print(f"error: {exc}")
    return 1
