"""What the merge queue's gate reads of a project once a pass, the merge requests it opens for a run's work, and
its spans (``service.gate``, ``service.gate_pass``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from evo_agents.hub.autonomy import core as autonomy

OPEN_RETRY = timedelta(hours=1)
MAX_REVISIONS = 500


@dataclass(frozen=True)
class Project:
    id: int
    name: str
    policy: dict
    repos: dict[str, autonomy.RepoFacts]
    revisions: list[tuple[datetime, dict | None]]
    owner_id: int | None
    charter: dict


@dataclass
class Candidate:
    source: str
    branch: str
    title: str
    description: str
    run_id: int | None
    plan_id: str | None
    steps: list[str]
    row_id: int | None
