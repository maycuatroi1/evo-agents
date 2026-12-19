"""The pull request of a plan run's own branch, and the wait on its merge (``runs.service.plan_pulls``)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from evo_agents.hub.server.decisions.models import Decision
from evo_agents.hub.server.runs.models.limits import LINE

MAX_REASON_CHARS = 600


class PlanPullIn(BaseModel):
    repo: str = Field(min_length=1, max_length=200, pattern=LINE, description="the run's repo of the branch")
    step_key: str = Field(
        min_length=1, max_length=200, pattern=LINE, description="the step that needs the branch merged"
    )
    reason: str | None = Field(
        None, max_length=MAX_REASON_CHARS, description="what the step does once the branch is merged, for the owner"
    )


class PlanPull(BaseModel):
    repo: str
    branch: str
    base: str | None = Field(None, description="the branch the pull request merges into")
    url: str | None = None
    number: int | None = None
    head_sha: str | None = Field(None, description="the commit of the branch on GitHub the pull request shows")
    opened: bool = Field(description="the hub opened it now; false when it was open already")
    nothing: str | None = Field(
        None, description="why there is no pull request to merge, such as the branch is in its base already"
    )
    wait: Decision | None = Field(None, description="the wait of the run that the merge of the pull request wakes")
