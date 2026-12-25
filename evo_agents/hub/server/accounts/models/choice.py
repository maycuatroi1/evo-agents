"""What the choice of an account for a run reads and decides (``evo_agents.hub.server.accounts.service.choice``): a
secret and a run as it reads them, the state of an account, a choice per variable, a failover, and the cooldown of
an OAuth account that needs a new sign-in."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from evo_agents.hub.accounts import Window

RELOGIN_REASON = "needs-relogin: the OAuth refresh token was refused; run evo-agents hub account oauth-login again"
RELOGIN_SPAN = timedelta(days=3650)
DISABLED_REASON = "Claude Code access disabled"
DISABLED_SPAN = RELOGIN_SPAN


class Secret(Protocol):
    id: int
    name: str
    kind: str
    env_var: str | None
    on_worker: bool
    share_id: int | None
    for_run: bool
    agent: str | None


class Run(Protocol):
    id: int
    owner_id: int
    project_id: int
    curator: object | None


@dataclass(frozen=True)
class AccountState:
    weight: int
    priority: int
    paused: bool
    cooling_until: datetime | None
    rotation: float
    five_hour: Window | None = None
    seven_day: Window | None = None
    disabled: bool = False


NEW_ACCOUNT = AccountState(weight=1, priority=0, paused=False, cooling_until=None, rotation=0.0)


@dataclass(frozen=True)
class Choice:
    secret: Secret | None
    how: str | None
    rotation: float | None = None
    note: str | None = None
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decisions:
    states: dict[int, AccountState]
    choices: dict[str, Choice]
    policies: dict[str, dict]


@dataclass(frozen=True)
class Failover:
    secret: Secret | None
    failovers: int
    cooling_until: datetime
    reason: str | None = None
    ready_at: datetime | None = None
    may_move: bool = False
