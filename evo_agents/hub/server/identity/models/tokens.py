"""The shape of one of the caller's tokens (``evo_agents.hub.server.identity.routes.tokens``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MAX_ID = 2**63 - 1


class TokenRow(BaseModel):
    id: int
    kind: Literal["machine", "web", "worker", "run", "oauth"] = Field(
        description="run: the token of a run of yours that runs as you (evo_agents.hub.server.runs.service.access); "
        "oauth: a grant you gave an OAuth client, such as claude.ai, to open /mcp as you"
    )
    host: str | None
    client: str | None = Field(None, description="oauth: the client_name of the client's metadata document")
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    revoked_at: datetime | None
    state: Literal["active", "revoked", "expired"]
    current: bool
