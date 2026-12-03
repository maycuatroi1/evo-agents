"""The shapes of a scrub of a leaked value from a project under /v1/projects/{project}/secret-scrubs
(``routes.scrubs``), and the kinds of rows it masks."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import Path
from pydantic import BaseModel, Field, SecretStr

from evo_agents.hub.credentials.core import MAX_SECRET_BYTES
from evo_agents.hub.server.base.models import StrictModel
from evo_agents.hub.tables.areas.credentials import SCRUB_STATES

MIN_SCRUB_CHARS = 8  # a shorter value would mask ordinary words across the project
SHA256_PREFIX_CHARS = 8  # what the audit and the scrub's row keep of the value's SHA-256
# The kinds of rows a scrub masks, in the order it reports them (``repository.scrubs.FIELDS``).
KINDS = ("run_events", "runs", "chat_messages", "inbox", "notifications", "decisions", "answers")
TOO_SHORT = f"a value to scrub has at least {MIN_SCRUB_CHARS} characters: a shorter one would mask ordinary words"

ScrubId = Annotated[int, Path(ge=1, description="the scrub's id")]


class SecretScrubRequest(StrictModel):
    value: SecretStr = Field(
        min_length=MIN_SCRUB_CHARS,
        max_length=MAX_SECRET_BYTES,
        description=f"the leaked value, {MIN_SCRUB_CHARS} to {MAX_SECRET_BYTES} bytes of UTF-8; never stored in the "
        "clear, never shown again",
    )


class SecretScrub(BaseModel):
    """A scrub as its project's admins see it: what it masked, never the value."""

    id: int
    project: str
    value_sha256: str = Field(description=f"the first {SHA256_PREFIX_CHARS} hex digits of the SHA-256 of the value")
    counts: dict[str, int] = Field(description=f"the rows it masked by kind, of {', '.join(KINDS)}")
    kg_build: int | None = Field(description="the build of the project's graph it queued; null when none was")
    state: Literal[SCRUB_STATES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="where its scan of the project's transcripts is: scanning, done or failed"
    )
    sessions: list[str] | None = Field(
        description="the sessions whose transcripts hold the value, which `hub sessions delete` deletes; null until "
        "the scan is done"
    )
    error: str | None = Field(description="why the scan failed; null unless it did")
    created_at: datetime
    scanned_at: datetime | None
