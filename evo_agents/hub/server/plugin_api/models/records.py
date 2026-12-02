"""The shapes of a plugin's records over HTTP (``routes.records``), the names and sizes a record keeps to, and
``Reach``, what one call may reach of them (``repository.records`` is the design)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from evo_agents.hub.access import ProjectRules
from evo_agents.hub.server.base.models import StrictModel

COLLECTION = r"^[a-z][a-z0-9_-]{0,62}$"
KEY = r"^[A-Za-z0-9][A-Za-z0-9._~:@=+-]{0,199}$"
MAX_BODY_BYTES = 64 * 1024  # a record's body as compact JSON
MAX_PAGE = 200
WRITER = "writer"  # the audience that is the record's writer alone
EVERYONE = "everyone"  # the audience that is every person the level reaches
AUDIENCES = (WRITER, EVERYONE)


class RecordError(Exception):
    """A call the records refuse; ``status`` is the HTTP status the hub answers with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Reach:
    """What one call of plugin ``plugin_id`` may reach of the records of project ``project_id``."""

    project_id: int
    plugin_id: int
    rules: ProjectRules
    max_level: str | None  # the highest level the call reaches; None reaches none
    user_id: int | None = None  # the person the call is for; None for a call with no caller
    sink: str | None = None  # the sink the call reads through; None reads by the grant alone
    people: frozenset[int] = field(default_factory=frozenset)  # who the read must be cleared for (the chat run's two)

    def sees_level(self, level: str) -> bool:
        """Whether a record at ``level`` is within this call's reach: the read rule of the project's ladder."""
        label = {"level": level, "projects": [self.rules.name]}
        if self.sink is None:
            return self.rules.visible_by_grant(label, self.max_level)
        return self.rules.visible(label, self.max_level, self.sink)

    def levels(self) -> list[str]:
        return [level for level in self.rules.levels if self.sees_level(level)]

    def sees(self, row) -> bool:
        """Whether this call sees a stored row: its level, and for a call for a person the audience it names."""
        if not self.sees_level(row.level):
            return False
        return self.user_id is None or self._audience(row.audience_user_id)

    def _audience(self, named: int | None) -> bool:
        return named is None or (self.people or frozenset({self.user_id})) == frozenset({named})


class RecordIn(StrictModel):
    body: dict[str, Any] = Field(description=f"a JSON object, at most {MAX_BODY_BYTES // 1024} KiB")
    level: str | None = Field(None, description="a level of the project's ladder; default: its default label's")
    audience: Literal["writer", "everyone"] | None = Field(
        None, description="writer: only the person who writes it sees it; default: everyone the level reaches"
    )
    revision: int | None = Field(None, ge=0, description="0: a new record; n: the record at revision n; none: either")


class RecordOut(BaseModel):
    collection: str
    key: str
    revision: int
    level: str
    audience: Literal["writer", "everyone"]
    body: dict[str, Any]
    created_by: str | None = Field(description="the login of the writer; none for a job or an event")
    created_at: datetime
    updated_by: str | None
    updated_at: datetime


class RecordPage(BaseModel):
    records: list[RecordOut]
    next_after: str | None = Field(description="the key to pass as `after` for the next page; none at the end")


__all__ = [
    "AUDIENCES",
    "COLLECTION",
    "EVERYONE",
    "KEY",
    "MAX_BODY_BYTES",
    "MAX_PAGE",
    "Reach",
    "RecordError",
    "RecordIn",
    "RecordOut",
    "RecordPage",
    "WRITER",
]
