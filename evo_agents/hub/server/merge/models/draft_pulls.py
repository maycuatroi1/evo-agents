"""The draft pull requests of run branches (``service.draft_pulls``): what opening one made, a draft kept on a run,
what GitHub says of it, and the limits of the pass that settles them."""

from __future__ import annotations

from dataclasses import dataclass, field

KINDS = ("chat", "task")
WATCH_DAYS = 30
CHECK_MINUTES = 10
SETTLE_MINUTES = 30
SETTLE_BATCH = 20
MAX_LINKED = 5
MAX_PULLS = 50


@dataclass(frozen=True)
class Made:
    pull: dict | None
    opened: bool
    base: str | None
    nothing: str | None = None
    closed: dict | None = None


@dataclass(frozen=True)
class Draft:
    run_id: int
    project_id: int
    branch: str
    repo: str
    owner: str
    name: str
    number: int
    base: str | None
    url: str
    noted: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    state: str
    comment: str | None = None
    replaced_by: int | None = None
    base: str | None = None
    head: str | None = None
    paths: tuple[str, ...] = ()
