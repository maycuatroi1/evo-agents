"""The shapes of GET /v1/admin/credentials (``routes.inventory``): every member's credentials as a hub admin audits
them, without a value."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from evo_agents.hub.credentials.core import PROVIDER_KIND, SECRET_KINDS

ENDS_SOON_DAYS = 7
INVENTORY_KINDS = (*SECRET_KINDS, PROVIDER_KIND)
INVENTORY_STATES = ("ready", "ends-soon", "expired", "paused", "cooling", "needs-relogin")


class AdminCredential(BaseModel):
    """A credential of a member or of an agent as a hub admin sees it: its metadata, never its value or its seal."""

    id: int = Field(description="the secret's id, which its audit rows name as secret:<id>")
    owner: str | None = Field(description="the login of the member who owns it; null for an agent's own")
    agent: str | None = Field(description="the handle of the agent that owns it; null for a member's")
    agent_project: str | None = Field(description="the project of that agent")
    name: str
    kind: Literal[INVENTORY_KINDS]  # pyright: ignore[reportInvalidTypeForm]
    env_var: str | None = Field(description="kinds env and provider: the variable it sets")
    url_prefix: str | None = Field(description="kinds git and forge: the https prefix of the origins it answers for")
    projects: list[str] = Field(description="the projects whose runs get it; empty for a personal secret")
    workers: list[str] = Field(description="the workers it is bound to; empty for any worker of its owner")
    pools: list[str] = Field(description="the worker pools it is bound to, each node of each")
    state: Literal[INVENTORY_STATES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description=f"expired, paused, cooling, needs-relogin (an OAuth account whose refresh token was refused), "
        f"ends-soon (it expires within {ENDS_SOON_DAYS} days) or ready, now"
    )
    expires_at: datetime | None
    last_leased_at: datetime | None = Field(description="when a run last took it; null before any")
    created_at: datetime
    updated_at: datetime = Field(description="when its value was last written")
    shares: int = Field(description="its shares neither revoked nor ended")
