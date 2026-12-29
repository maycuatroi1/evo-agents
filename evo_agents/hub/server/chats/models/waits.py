"""What the open and settled waits of a chat thread say, for the card pinned at its head."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

WAIT_STATES = ("waiting", "done", "failed", "expired", "stopped")
WAIT_KINDS = ("workflow_run", "pull_request", "plan_step", "task", "network", "time", "event")


class ThreadWait(BaseModel):
    decision_id: int
    run_id: int
    project: str
    reason: str = Field(description="what the agent said it waits for (--reason)")
    kind: Literal[WAIT_KINDS] = Field(  # pyright: ignore[reportInvalidTypeArguments]
        description="what it waits on: a GitHub workflow run or pull request, a plan step, a task, a network, or a time"
    )
    state: Literal[WAIT_STATES] = Field(  # pyright: ignore[reportInvalidTypeArguments]
        description=(
            "waiting: still open; done: what it waited for came; failed: it came and failed (a failed job, failed "
            "checks, a conflict); expired: its time came first; stopped: a person stopped it"
        )
    )
    repo: str | None = Field(None, description="owner/name of the workflow run or pull request")
    number: int | None = Field(None, description="the pull request's number")
    run_number: int | None = Field(None, description="the workflow run's id on GitHub")
    url: str | None = Field(None, description="the run or pull request on GitHub")
    started_at: datetime = Field(description="when the agent began to wait")
    until: datetime | None = Field(None, description="the latest it wakes (--until)")
    ended_at: datetime | None = Field(None, description="when it settled; null while waiting")
    jobs_done: int | None = Field(None, description="jobs of the workflow run that completed; null when not read")
    jobs_total: int | None = Field(None, description="jobs GitHub lists for the workflow run; null when not read")


class ThreadWaits(BaseModel):
    waits: list[ThreadWait] = Field(description="open waits first, then the latest settled, newest first")
