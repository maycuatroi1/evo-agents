"""The shapes of a project's gateway call log (``evo_agents.hub.server.hub_admin.routes.gateway_calls``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from evo_agents.hub.server.hub_admin.models.dlp_policy import DlpFinding

DEFAULT_LIMIT = 100
MAX_LIMIT = 500

Surface = Literal["gateway_proxy", "hub_runtime"]
CallAction = Literal["sent", "redacted", "blocked"]


@dataclass(frozen=True)
class CallFilter:
    login: str | None = None
    model: str | None = None
    sink: str | None = None
    surface: str | None = None
    action: str | None = None
    kind: str | None = None
    since: datetime | None = None
    until: datetime | None = None


class GatewayCall(BaseModel):
    """One model call a run of the project sent through the hub: who dispatched the run, the model, the provider
    account it went to (sink), what the DLP policy found in it by kind, and whether it went as sent, redacted or
    blocked."""

    id: int
    run_id: int | None
    login: str | None
    model: str | None
    sink: str | None
    surface: Surface
    action: CallAction
    findings: list[DlpFinding]
    at: str


class GatewayCalls(BaseModel):
    project: str
    calls: list[GatewayCall]
    next_before: int | None
