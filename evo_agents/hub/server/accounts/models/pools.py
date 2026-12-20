"""The shapes of the account pools of a project and the path parameters of their routes
(``evo_agents.hub.server.accounts.service.pools`` says what each route does)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any

from fastapi import Path
from pydantic import BaseModel, Field

from evo_agents.hub.accounts import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_FIVE_HOUR_CEILING_PCT,
    DEFAULT_HARD_RESERVE_PCT,
    DEFAULT_MAX_FAILOVERS,
    DEFAULT_STRATEGY,
    MAX_COOLDOWN_SECONDS,
    MAX_FAILOVERS,
    MAX_PCT,
    MIN_COOLDOWN_SECONDS,
    Strategy,
)
from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.server.base.models import LOGIN_NAME, StrictModel
from evo_agents.hub.server.errors import ErrorBody

POOL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
DEFAULT_PREFIX = "default:"
MEMBER_KINDS = ("env", PROVIDER_KIND)
PoolName = Annotated[
    str,
    Path(
        pattern=rf"^({POOL_NAME.pattern[1:-1]}|{DEFAULT_PREFIX}{LOGIN_NAME[1:-1]})$",
        description="the pool's name, 1 to 40 characters; default:LOGIN names the caller's Default pool",
    ),
]
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}
NEEDS_POOL = (
    "agent @{handle} has no account pool, so a run of it has no account to use: ask an admin of "
    "project {project} to attach one (`evo-agents hub agent account-pool {handle} POOL`)"
)


COOLDOWN_DOC = "how long an account cools down after a usage limit that gave no reset time"
FAILOVER_DOC = "whether a run that hits a usage limit goes on with another account"
MAX_FAILOVERS_DOC = "at most how many times a run moves on"


class PoolWrite(StrictModel):
    name: str = Field(pattern=POOL_NAME.pattern, description="1 to 40 characters, unique in the project in any case")
    strategy: Strategy = Field(DEFAULT_STRATEGY, description="how a run picks among the pool's accounts")
    cooldown_seconds: int = Field(
        DEFAULT_COOLDOWN_SECONDS, ge=MIN_COOLDOWN_SECONDS, le=MAX_COOLDOWN_SECONDS, description=COOLDOWN_DOC
    )
    failover: bool = Field(True, description=FAILOVER_DOC)
    max_failovers: int = Field(DEFAULT_MAX_FAILOVERS, ge=0, le=MAX_FAILOVERS, description=MAX_FAILOVERS_DOC)
    hard_reserve_pct: int = Field(
        DEFAULT_HARD_RESERVE_PCT,
        ge=0,
        le=MAX_PCT,
        description="quota-pacing: the share of a weekly window kept back while another account has more",
    )
    five_hour_ceiling_pct: int = Field(
        DEFAULT_FIVE_HOUR_CEILING_PCT,
        ge=1,
        le=MAX_PCT,
        description="quota-pacing: the five-hour use above which an account waits while a cooler one is ready",
    )


class PoolPolicy(StrictModel):
    """What PATCH .../account-pools/{pool} changes; a field left out stays as it is."""

    strategy: Strategy | None = None
    cooldown_seconds: int | None = Field(
        None, ge=MIN_COOLDOWN_SECONDS, le=MAX_COOLDOWN_SECONDS, description=COOLDOWN_DOC
    )
    failover: bool | None = Field(None, description=FAILOVER_DOC)
    max_failovers: int | None = Field(None, ge=0, le=MAX_FAILOVERS, description=MAX_FAILOVERS_DOC)
    hard_reserve_pct: int | None = Field(None, ge=0, le=MAX_PCT)
    five_hour_ceiling_pct: int | None = Field(None, ge=1, le=MAX_PCT)


class AccountAdd(StrictModel):
    name: str = Field(min_length=1, max_length=64, description="the name of the account: one of yours, or an agent's")
    agent: str | None = Field(
        None, description="the handle of the agent of the project that owns the account; null: your own account"
    )


class PoolAccount(BaseModel):
    id: int = Field(description="the id of its secret, which audit lines name it by")
    name: str
    kind: str = Field(description="env or provider")
    env_var: str | None = Field(description="the variable an env account sets; null for a provider account")
    provider: str = Field(description="who it signs in to: claude, anthropic, openai ... or a catalog id")
    category: str = Field(description="model: the runtime's own sign-in or a provider account; service: any other")
    owner: str | None = Field(description="the member who owns it; null for an agent's account")
    agent: str | None = Field(description="the agent that owns it; null for a member's account")
    weight: int = Field(1, description="its share of the picks under weighted-round-robin")
    priority: int = Field(0, description="the order fill-first takes it in, lowest first")
    paused: bool
    cooldown_until: datetime | None
    expires_at: datetime | None
    added_by: str
    added_at: datetime
    last_usage: dict | None = Field(
        None, description="its last usage: windows five_hour and seven_day (a weekly budget's among them), 0 to 1"
    )


class AccountPool(BaseModel):
    id: int
    project: str
    name: str
    strategy: str = Field(DEFAULT_STRATEGY, description="how a run picks among its accounts")
    hard_reserve_pct: int = DEFAULT_HARD_RESERVE_PCT
    five_hour_ceiling_pct: int = DEFAULT_FIVE_HOUR_CEILING_PCT
    cooldown_seconds: int = Field(DEFAULT_COOLDOWN_SECONDS, description=COOLDOWN_DOC)
    failover: bool = Field(True, description=FAILOVER_DOC)
    max_failovers: int = Field(DEFAULT_MAX_FAILOVERS, description=MAX_FAILOVERS_DOC)
    is_default: bool = Field(
        False, description="the caller's Default pool: their own accounts bound to the project, by their policy"
    )
    owner: str | None = Field(None, description="the member whose Default pool it is; null for any other pool")
    agent: str | None = Field(
        None,
        description="the agent whose own accounts it shows, by the default policy; no row holds such a pool, so its id "
        "is the negative of the agent's id and its name @HANDLE",
    )
    created_by: str
    created_at: datetime
    accounts: list[PoolAccount]
    agents: list[str] = Field(description="the handles of the agents that use it")
