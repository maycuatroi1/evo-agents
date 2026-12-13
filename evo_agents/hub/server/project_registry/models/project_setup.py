"""What a project has set up of its features (``evo_agents.hub.server.project_registry.routes.project_setup``)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SETUP_FEATURES = (
    "srs",
    "merge_queue",
    "releases",
    "cron_jobs",
    "browser",
    "curator",
    "goals",
    "problems",
    "opportunities",
    "signals",
    "rules",
    "skills",
    "memories",
    "plans",
    "kg",
)

SetupFeature = Literal[SETUP_FEATURES]  # pyright: ignore[reportInvalidTypeForm]


class FeatureSetup(BaseModel):
    """One feature of the project and whether it is set up."""

    id: SetupFeature
    ready: bool = Field(
        description="set up or holding data: srs has a live document, merge_queue a policy or a merge request, "
        "releases a schedule, cron_jobs a job, browser an identity, curator a charter whose schedules are not all "
        "paused or a review run, signals a live key, and the others one row of their own"
    )


class ProjectSetup(BaseModel):
    """Which features of a project are set up; a feature the hub turns off is GET /v1/features's to say."""

    project: str
    features: list[FeatureSetup]
