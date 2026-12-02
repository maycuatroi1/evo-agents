"""The crew of a run: the runs it asked, the run that asked it, its trace and the Orchestrator's open threads about it
(``evo_agents.hub.server.agents.service.crew`` says the rules)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from evo_agents.hub.server.systems.models.work_status import Outcome


class CrewRun(BaseModel):
    run_id: int
    project: str = Field(description="the project the run belongs to")
    agent: str | None = Field(description="the handle of its agent; null for a run with no agent profile")
    goal: str | None = Field(
        description="the goal of its brief; null for none, and when its project's content is withheld"
    )
    state: str
    at: datetime = Field(description="when it was queued")
    needs_person: bool = Field(description="a decision of it that asks a person is open")
    content_withheld: bool = Field(
        description="its project has no grant of the caller, or its label is above what the project of this run lets "
        "in: its goal and what is left are left out, its agent, state and outcome stay"
    )


class CrewAsked(CrewRun):
    outcome: Outcome | None = Field(description="what its agent recorded (agent answer --outcome); null for none")
    left: str | None = Field(description="what it named as still to do; null for nothing, and when withheld")


class CrewTrace(BaseModel):
    id: int
    system: str = Field(description="the slug of the system whose trace it is")
    project: str = Field(description="the project of that system")
    work_chat_id: int | None = Field(description="the work chat of the trace when the caller reads it")


class CrewThread(BaseModel):
    id: int
    rule: str
    question: str = Field(description="what the thread is about")
    chat_id: int | None
    root_id: int | None = Field(description="the first message of the thread")


class RunCrew(BaseModel):
    asked_by: CrewRun | None = Field(description="the run that asked this one; null for none")
    asked: list[CrewAsked] = Field(description="the runs this one asked, the oldest first")
    trace: CrewTrace | None = Field(description="the trace this run is a span of, when the caller reads it")
    orchestrator_threads: list[CrewThread] = Field(
        description="the open threads of a system's Orchestrator about this run, the newest first"
    )
