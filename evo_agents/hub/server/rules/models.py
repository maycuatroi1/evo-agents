"""The request and response models of the rules, and their limits."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import Path
from pydantic import BaseModel, Field, field_validator, model_validator

from evo_agents.hub import rules
from evo_agents.hub.memory.files import MAX_NAME
from evo_agents.hub.server.base.models import PROJECT_NAME, StrictModel

MAX_REVISION = 2**31 - 1
MAX_LABEL_CHARS = 2000  # of a label as JSON
RuleRef = Annotated[str, Path(pattern=rules.REF, description="R-<number>")]
Scope = Literal[rules.SCOPES]  # pyright: ignore[reportInvalidTypeForm]
Status = Literal[rules.STATUSES]  # pyright: ignore[reportInvalidTypeForm]


class Rule(BaseModel):
    """A rule at one revision."""

    code: str = Field(description="R-<number>, unique on the hub and never given again")
    number: int
    scope: Scope
    project: str | None = Field(description="the project of a rule of a project or a repo; null for a personal one")
    repo: str | None = Field(description="the repo of a rule of scope repo")
    path: str | None = Field(description="the path in the repo it is limited to; null for the whole repo")
    owner: str | None = Field(description="the person a personal rule is of")
    content: str = Field(description="what the agent must do or never do")
    status: Status
    source: str = Field(description="where it came from: manual, memory, run, chat, session or curator")
    source_ref: str | None = Field(description="where in the source: run:<id>, chat:<id>, memory:<id>")
    memory_id: int | None = Field(description="the feedback memory it was made from, while that memory exists")
    label: dict = Field(description="its sensitivity label, as the read rule of the project reads it")
    author: str = Field(description="who made it")
    revision: int
    recurrences: int = Field(description="how many times a correction said it again while it was active")
    note: str | None = Field(description="what the writer said of this revision")
    written_by: str = Field(description="who wrote this revision")
    created_at: datetime = Field(description="when the rule was made")
    written_at: datetime = Field(description="when this revision was written")
    asked_of: str | None = Field(None, description="a rule proposed from a correction: the person it is shown to")
    evidence: str | None = Field(None, description="a rule proposed from a correction: the words of the correction")


class RuleWritten(Rule):
    created: bool = Field(description="true when this write made the rule")
    changed: bool = Field(description="false when the newest revision is this already: nothing was written")


class RuleRevision(BaseModel):
    revision: int
    status: Status
    note: str | None
    written_by: str
    written_at: datetime
    changed: list[str] = Field(description="the fields whose value differs from the revision before")


class RuleRecurrence(BaseModel):
    """A correction that said the rule again while it was active."""

    number: int
    evidence: str = Field(description="the words of the correction")
    source: str = Field(description="where they were read: run, chat, session or curator")
    source_ref: str | None
    recorded_by: str | None = Field(description="who recorded it; null for the hub itself")
    created_at: datetime


class RuleLoad(BaseModel):
    """A run whose prompt the block of active rules was built for, and what it did with the rule."""

    run_id: int
    project: str
    revision: int = Field(description="the revision of the rule it read")
    outcome: Literal[rules.LOAD_OUTCOMES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="loaded: in the run's prompt; cut: left out because the block's budget was spent"
    )
    loaded_at: datetime


class RuleShown(Rule):
    revisions: list[RuleRevision] = Field(description="every revision, the newest first")
    recurrence_list: list[RuleRecurrence] = Field(
        description=f"the newest {rules.SHOWN_RECURRENCES} recurrences, the newest first"
    )
    loads: int = Field(0, description="how many runs had it in their prompt")
    cuts: int = Field(0, description="how many runs left it out because the block's budget was spent")
    load_list: list[RuleLoad] = Field(
        default_factory=list, description=f"the newest {rules.SHOWN_LOADS} loads and cuts, the newest first"
    )


def _said(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("says something")
    return value


def _label(label: dict | None) -> dict | None:
    if label is not None and (len(label) > rules.MAX_LABEL_KEYS or len(str(label)) > MAX_LABEL_CHARS):
        raise ValueError(f"a label has at most {rules.MAX_LABEL_KEYS} keys and {MAX_LABEL_CHARS} characters")
    return label


class RuleNew(StrictModel):
    """A new rule: its scope, its content or the feedback memory it is made from, and its status."""

    scope: Scope
    project: str | None = Field(None, pattern=PROJECT_NAME, description="the project of a rule of a project or a repo")
    repo: str | None = Field(None, min_length=1, max_length=rules.MAX_REPO_CHARS, description="scope repo: its repo")
    path: str | None = Field(
        None, min_length=1, max_length=rules.MAX_PATH_CHARS, description="scope repo: a path in it; null for all of it"
    )
    content: str | None = Field(
        None, min_length=1, max_length=rules.MAX_CONTENT_CHARS, description="null: the body of from_memory"
    )
    from_memory: str | None = Field(
        None,
        min_length=4,
        max_length=MAX_NAME,
        description="the file name of a feedback memory of yours to make the rule from; the rule keeps a link to it",
    )
    memory_location: str | None = Field(
        None, min_length=1, max_length=255, description="the memory's location, when the name alone names several"
    )
    status: Literal[rules.PROPOSED, rules.ACTIVE] = rules.ACTIVE  # pyright: ignore[reportInvalidTypeForm]
    source: Literal[rules.SOURCES] = rules.MANUAL  # pyright: ignore[reportInvalidTypeForm]
    source_ref: str | None = Field(None, min_length=1, max_length=rules.MAX_SOURCE_REF_CHARS)
    label: dict | None = Field(None, description="its label; null: the memory's, else the project's default")
    note: str | None = Field(None, max_length=rules.MAX_NOTE_CHARS, description="why, for the history")

    @field_validator("content")
    @classmethod
    def _content(cls, content: str | None) -> str | None:
        return None if content is None else _said(content)

    @field_validator("label")
    @classmethod
    def _bounded(cls, label: dict | None) -> dict | None:
        return _label(label)

    @model_validator(mode="after")
    def _whole(self):
        if (self.scope == rules.PERSONAL) == (self.project is not None):
            raise ValueError("a personal rule has no project, and a rule of a project or a repo names its project")
        if (self.scope == rules.REPO) != (self.repo is not None) or (self.path is not None and self.repo is None):
            raise ValueError("a rule of scope repo names its repo (and maybe a path), and no other rule does")
        if self.content is None and self.from_memory is None:
            raise ValueError("a rule says its content, or names the memory it is made from")
        if self.memory_location is not None and self.from_memory is None:
            raise ValueError("memory_location goes with from_memory")
        if self.path is not None:
            self.path = self.path.strip("/") or None
        return self


class RuleWrite(StrictModel):
    """The next revision of a rule: what it says and its label; what is left out is kept."""

    content: str | None = Field(None, min_length=1, max_length=rules.MAX_CONTENT_CHARS)
    label: dict | None = None
    note: str | None = Field(None, max_length=rules.MAX_NOTE_CHARS, description="why, for the history")
    if_revision: int | None = Field(None, ge=1, description="409 unless the rule is at this revision now")

    @field_validator("content")
    @classmethod
    def _content(cls, content: str | None) -> str | None:
        return None if content is None else _said(content)

    @field_validator("label")
    @classmethod
    def _bounded(cls, label: dict | None) -> dict | None:
        return _label(label)


class RuleStatusChange(StrictModel):
    """Accept or retire a rule, as its next revision."""

    note: str | None = Field(None, max_length=rules.MAX_NOTE_CHARS, description="why, for the history")
    if_revision: int | None = Field(None, ge=1, description="409 unless the rule is at this revision now")


class RuleProposal(StrictModel):
    """A rule an agent proposes from a person's correction (POST /v1/rules/propose in a local session, POST
    /v1/worker/runs/{id}/rules in a run): what it says, its scope, the words of the correction, and the active rule it
    says again when the agent knows it."""

    content: str = Field(min_length=1, max_length=rules.MAX_CONTENT_CHARS, description="the rule, in one line")
    evidence: str = Field(min_length=1, max_length=rules.MAX_EVIDENCE_CHARS, description="the words of the correction")
    scope: Literal["project", "personal", "repo"] = rules.PROJECT  # pyright: ignore[reportInvalidTypeForm]
    project: str | None = Field(None, pattern=PROJECT_NAME, description="a local session: the project it was read in")
    repo: str | None = Field(None, min_length=1, max_length=rules.MAX_REPO_CHARS, description="scope repo: its repo")
    path: str | None = Field(None, min_length=1, max_length=rules.MAX_PATH_CHARS, description="scope repo: a path")
    of_rule: str | None = Field(None, pattern=rules.REF, description="the active rule it says again, R-<number>")

    @field_validator("content", "evidence")
    @classmethod
    def _text(cls, value: str) -> str:
        return _said(value)

    @model_validator(mode="after")
    def _whole(self):
        if (self.scope == rules.REPO) != (self.repo is not None) or (self.path is not None and self.repo is None):
            raise ValueError("a rule of scope repo names its repo (and maybe a path), and no other rule does")
        if self.path is not None:
            self.path = self.path.strip("/") or None
        return self


class RuleProposed(BaseModel):
    """What a proposal became: a recurrence of an active rule, or a new proposed rule."""

    recurrence: bool = Field(description="true: it said an active rule again, which counted a recurrence")
    number: int | None = Field(description="the recurrence's number in the rule, when it is one")
    asked_of: str | None = Field(description="the person the proposed rule is shown to; null for a recurrence")
    rule: Rule
