"""The gateway base of the commands of a hub feature served under ``/v1/x/<feature>/<project>/``."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import Any, Self

from evo_agents.clikit import Result, View
from evo_agents.hub.api import FeatureResource
from evo_agents.hub.cli.base import HubContext
from evo_agents.hub.client import HubError

Query = Mapping[str, Any] | list[tuple[str, Any]] | tuple[()]


def answer(ctx: HubContext, found: Any, view: Callable[[Any], View]) -> Result:
    return Result(found) if ctx.args.json else Result(found, view(found))


class PluginRoutes(FeatureResource):
    @classmethod
    def of(cls, ctx: HubContext) -> Self:
        return cls(ctx.hub, ctx.args.project)

    def call(self, method: str, *parts: Any, body: dict | None = None, query: Query = ()) -> Any:
        try:
            return self.hub.call(method, self.path(*parts, query=query), body)
        except HubError as exc:
            detail = exc.payload.get("detail") if isinstance(exc.payload, dict) else None
            for line in self.problems(detail or []):
                print(line, file=sys.stderr)
            raise

    def object(self, method: str, *parts: Any, body: dict | None = None, query: Query = ()) -> dict:
        found = self.call(method, *parts, body=body, query=query)
        if not isinstance(found, dict):
            raise HubError(f"the hub answered {method} {self.path(*parts, query=query)} with no JSON object")
        return found

    def problems(self, detail: Any) -> list[str]:
        return []
