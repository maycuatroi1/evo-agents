"""The shapes of POST /v1/projects/{project}/access-check (``routes.access_check``): which account a new run would
get for a variable, and why, step by step as the resolver walks; never a value."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from evo_agents.hub.profiles import HANDLE_PATTERN
from evo_agents.hub.server.base.models import StrictModel

ACCESS_STEPS = ("manual", "agent_account", "agent_pool", "default_pool", "share", "read_secret")
STEP_RESULTS = ("used", "skipped", "not_reached")
ACCOUNT_STATES = ("ready", "paused", "cooling", "ended")
ENV_VAR_PATTERN = r"^[A-Z_][A-Z0-9_]*$"
MAX_WORKER_NAME_CHARS = 200


class AccessAsk(StrictModel):
    env_var: str = Field(pattern=ENV_VAR_PATTERN, max_length=200, description="the variable a run would be given")
    agent: str | None = Field(
        None, pattern=HANDLE_PATTERN, description="the agent's handle; null for the project's default agent"
    )
    worker: str | None = Field(
        None,
        min_length=1,
        max_length=MAX_WORKER_NAME_CHARS,
        description="the name of a worker of yours or shared in the project the run would be pinned to; null for any",
    )


class AccessAccount(BaseModel):
    """An account a step weighed: its lease name and its state now, never its value."""

    name: str = Field(description="the name the run would be leased it under, such as @pool.main:claude-a")
    state: Literal[ACCOUNT_STATES]  # pyright: ignore[reportInvalidTypeForm]
    cooling_until: datetime | None = Field(description="state cooling: when it is ready again")


class AccessStep(BaseModel):
    """One step of the resolver, in its order: whether it gave the account, was passed over, or was never reached."""

    step: Literal[ACCESS_STEPS]  # pyright: ignore[reportInvalidTypeForm]
    result: Literal[STEP_RESULTS]  # pyright: ignore[reportInvalidTypeForm]
    reason: str = Field(description="why the step gave this result")
    accounts: list[AccessAccount] = Field(description="the accounts the step weighed for the variable")


class AccessCheck(BaseModel):
    """The account a run dispatched now would get for one variable, or why it would get none; nothing is leased,
    recorded or rotated by the check."""

    project: str
    env_var: str
    agent: str = Field(description="the handle of the agent the run would be of")
    worker: str | None = Field(description="the worker it was checked for; null for any")
    account: str | None = Field(description="the lease name of the account the run would get; null for none")
    how: str | None = Field(
        description="worker, pool, shared or cooling (every account cools and it takes the one ready first): how the "
        "resolver would take it; null for none"
    )
    reason: str = Field(description="in one sentence, why this account or why none")
    waits_until: datetime | None = Field(
        description="a pool-mode run whose accounts all cool down waits in the queue instead of falling back; when "
        "its first account is ready again"
    )
    steps: list[AccessStep] = Field(description="every step of the resolver, in its order")
