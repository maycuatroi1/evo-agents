"""The shapes of GET /v1/me/capacity (``evo_agents.hub.server.accounts.service.capacity`` says what each holds): the
room the viewer's model accounts have left, by pool, for the chip the web app shows when a pool runs low."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from evo_agents.hub.server.errors import ErrorBody

REFUSALS: dict[int | str, dict] = {401: {"model": ErrorBody}}


class CapacityWindow(BaseModel):
    """One usage window of the account with the most room in a pool."""

    percent: int = Field(description="whole percent of the window used now, 0 to 100; 0 once its reset has passed")
    resets_at: datetime | None = Field(description="when it resets; null when none is said or it has passed")


class CapacityPool(BaseModel):
    """The accounts of one provider that the caller may lease: their own and those shared with them."""

    id: str = Field(description="the pool: env:<variable> for a secret, gateway:<provider> for a provider account")
    provider: str = Field(description="who it signs in to: claude, anthropic, openai, or the catalog id of a gateway")
    accounts: int = Field(description="the accounts of the pool the caller may lease, paused ones apart")
    ready: int = Field(description="those a run may take now")
    cooling: int = Field(description="those cooling down after a usage limit, or needing a new sign-in")
    session: CapacityWindow | None = Field(description="the five-hour window of the account with the most room")
    weekly: CapacityWindow | None = Field(description="the seven-day window of the same account")
    reported_at: datetime | None = Field(description="when that account's usage was stored; null before any")


class Capacity(BaseModel):
    pools: list[CapacityPool] = Field(description="by provider; none for a caller with no model account")
