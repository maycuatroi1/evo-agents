"""An admin's pass of a hold of the hub's merge queue, the notice of a hold that waits for one, and its bounds
(``service.passes``, ``repository.passes``, ``models.view``)."""

from __future__ import annotations

from dataclasses import dataclass

MAX_REASON_CHARS = 1000
AUDIT_REASON_CHARS = 300
PERSON = "person"
NOTICE = "merge_held"


@dataclass(frozen=True)
class Pass:
    id: int
    sha: str | None
    login: str
    line: str
