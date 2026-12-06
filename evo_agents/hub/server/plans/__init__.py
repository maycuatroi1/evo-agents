"""Plans of a project: the hub holds them, and git keeps read-only copies (``docs/hub.md``)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans.models import Plan, Problem


class Conflict(ErrorBody):
    current: dict | None = Field(None, description="the plan as the hub holds it, when the caller may see it")


class Written(Plan):
    created: bool
    changed: bool = Field(description="false when the hub already held exactly this; no revision was added")
    warnings: list[Problem] = Field(description="what plan_semantics found; the plan was stored anyway")


READ_REFUSALS: dict[int | str, dict[str, Any]] = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}
REFUSALS: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorBody},
    404: {"model": ErrorBody},
    409: {"model": Conflict},
    413: {"model": ErrorBody},
    422: {"model": ErrorBody},
}
