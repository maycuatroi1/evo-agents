"""The shapes and limits of a member's emails (``evo_agents.hub.server.identity.routes.user_emails``)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

MAX_ID = 2**63 - 1
MAX_BODY_CHARS = 1000


class UserEmail(BaseModel):
    id: int
    email: str
    login: str
    created_at: datetime


class EmailAdd(BaseModel):
    email: str = Field(min_length=1, max_length=MAX_BODY_CHARS, description="one address; case does not matter")
