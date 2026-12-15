"""The Loop's words and shapes (contract loop/1) and the ``Engine`` interface. Pure: no query, no write."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from evo_agents.hub.srs.backlog import Group

ENGINES = ("rules/1", "rules/2")
RULES_1, RULES_2 = ENGINES
ENGINE = RULES_2

KINDS = ("brainstorm", "use_case", "build", "deliver", "discover", "act")
BRAINSTORM, USE_CASE, BUILD, DELIVER, DISCOVER, ACT = KINDS
CYCLES = ("business", "development")
BUSINESS, DEVELOPMENT = CYCLES
CYCLE_OF = {
    BRAINSTORM: BUSINESS,
    USE_CASE: BUSINESS,
    BUILD: DEVELOPMENT,
    DELIVER: DEVELOPMENT,
    DISCOVER: BUSINESS,
    ACT: BUSINESS,
}
PLUGIN_KINDS = ("growth_idea", "growth_draft", "growth_publish", "growth_invite", "growth_review")
CYCLE_OF.update(dict.fromkeys(PLUGIN_KINDS, BUSINESS))
ACCEPTANCE_GAP = "acceptance_gap"
PLAN_HELD = "plan_held"
PLUGIN_OFF = "plugin_off"
PLUGIN_ENGINE = "plugin/{}"

STATES = ("queued", "running", "watching", "waiting_human", "done", "cancelled")
QUEUED, RUNNING, WATCHING, WAITING_HUMAN, DONE, CANCELLED = STATES
FINISHED = (DONE, CANCELLED)
REASONS = {
    QUEUED: ("breaker", "concurrency", "rate", "worker", "type_refused", "out_of_scope"),
    RUNNING: (),
    WATCHING: ("stable", "auto_tasks", "split", "merge_queue", "triage"),
    WAITING_HUMAN: (
        "srs_review",
        "srs_finding",
        "srs_changes",
        "author_question",
        ACCEPTANCE_GAP,
        "run_decision",
        "loop_decision",
        "merge_blocked",
        "merge_manual",
        PLAN_HELD,
    ),
    DONE: (),
    CANCELLED: (
        "claim_invalidated",
        "claim_retired",
        "goal_paused",
        "goal_closed",
        "loop_off",
        "task_closed",
        "no_frame_task",
        "person",
        "dropped",
        "manual",
        "baseline",
    ),
}
ALL_REASONS = tuple(reason for reasons in REASONS.values() for reason in reasons)
EVENT_KINDS = (
    "created",
    "ready",
    "admitted",
    "dispatched",
    "waiting",
    "failed",
    "triaged",
    "asked",
    "done",
    "cancelled",
    "noted",
)
CREATED, READY, ADMITTED, DISPATCHED, WAITING, FAILED, TRIAGED, ASKED, DONE_EVENT, CANCELLED_EVENT, NOTED = EVENT_KINDS
STRATEGIST, BA = "@strategist", "@ba"
OWNER_OF = {BRAINSTORM: STRATEGIST, USE_CASE: BA, DISCOVER: STRATEGIST}
PROBLEM_CELL = "problem"
SOLUTION_CELLS = ("solution", "unique_value_proposition")
USE_CASE_MODES = ("always", "never", "auto")
ALWAYS, NEVER, AUTO_MODE = USE_CASE_MODES
ACT_KEY = "act:"
CLAIM_BUILD = "build:claim:"
SRS_BUILD = "build:srs:"


def item_stem(key: str) -> str:
    head, _, last = key.rpartition(":")
    return head if key.startswith(SRS_BUILD) and head and last.isdigit() else key


TESTING, VALIDATED, INVALIDATED, RETIRED = "testing", "validated", "invalidated", "retired"
ENDED_CLAIMS = (INVALIDATED, RETIRED)
ACTIVE, PAUSED, CLOSED = "active", "paused", "closed"
TODO, DOING, DONE_GROUP, CANCELLED_GROUP = "todo", "doing", "done", "cancelled"
CLOSED_GROUPS = (DONE_GROUP, CANCELLED_GROUP)
RUN_ENDED = ("done", "failed", "lost", "cancelled")
MERGE_FINAL = "done"
MERGED, REVERTED = "merged", "reverted"
MERGE_HELD = ("blocked", "paused")
ASKING = ("waiting", "parked")
DRAFT, IN_REVIEW, WITHDRAWN = "draft", "in_review", "withdrawn"
TRIAGE_AT, ASK_AT = 2, 3
TRIAGE_WAIT_MINUTES = 60


@dataclass(frozen=True)
class Event:
    id: int
    kind: str
    payload: dict
    created_at: datetime


@dataclass(frozen=True)
class GoalView:
    id: int
    code: str
    revision: int
    status: str
    has_metric: bool
    reached: bool | None
    canvas_id: int | None
    rank: int
    owner_id: int
    problem_id: int | None = None
    opportunity_id: int | None = None
    srs_document_id: int | None = None


@dataclass(frozen=True)
class ClaimView:
    id: int
    canvas_id: int
    canvas: str
    code: str
    status: str | None
    use_cases: tuple[str, ...] = ()
    cell: str | None = None
    delivery: str = "code"


@dataclass(frozen=True)
class ItemView:
    id: int
    kind: str
    key: str
    state: str
    reason: str | None
    goal_id: int | None
    claim_id: int | None = None
    srs_document_id: int | None = None
    use_case: str | None = None
    srs_version: int | None = None
    task_id: int | None = None
    plan_id: str | None = None
    run_id: int | None = None
    parent_id: int | None = None
    detail: Mapping = field(default_factory=dict)
    runs: tuple[int, ...] = ()
    attempts: int = 0
    failures: int = 0
    problem_id: int | None = None
    opportunity_id: int | None = None

    @property
    def finished(self) -> bool:
        return self.state in FINISHED

    @property
    def from_claim(self) -> bool:
        return self.kind == BUILD and self.key.startswith(CLAIM_BUILD)

    @property
    def from_srs(self) -> bool:
        return self.kind == BUILD and self.key.startswith(SRS_BUILD) and isinstance(self.detail.get("backlog"), dict)


@dataclass(frozen=True)
class TaskView:
    id: int
    number: int
    group: str | None
    sprint_active: bool = False
    due_on: date | None = None

    @property
    def open(self) -> bool:
        return self.group not in CLOSED_GROUPS


@dataclass(frozen=True)
class ApprovalView:
    version_id: int
    split_run_id: int | None
    split_ended: bool


@dataclass(frozen=True)
class RunView:
    id: int
    kind: str
    state: str
    plan_id: str | None = None
    steps_done: bool | None = None
    repos: tuple[str, ...] = ()
    finish_requested: bool = False
    decisions: int = 0
    proposals: int = 0

    @property
    def ended(self) -> bool:
        return self.state in RUN_ENDED

    @property
    def asks(self) -> bool:
        return self.state in ASKING and not self.finish_requested


@dataclass(frozen=True)
class VersionView:
    id: int
    document_id: int
    document: str
    number: int
    state: str
    decide: tuple[int, ...] = ()
    chat: str | None = None
    changes: bool = False


@dataclass(frozen=True)
class MergeView:
    id: int
    repo: str
    state: str
    after_sha: str | None
    merged_at: datetime | None
    checked: bool
    outside: bool = False


@dataclass(frozen=True)
class PlanSteps:
    repos: tuple[str, ...] = ()
    pending: bool = False
    held: tuple[str, ...] = ()

    @property
    def done(self) -> bool:
        return not self.pending and not self.held


@dataclass(frozen=True)
class Cover:
    plan_id: str
    completed: bool = False


@dataclass(frozen=True)
class Gap:
    plan_id: str
    revision: int
    missing: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()
    blocking: tuple[str, ...] = ()

    @property
    def criteria(self) -> list[str]:
        return sorted({*self.missing, *self.dropped})


@dataclass(frozen=True)
class View:
    now: datetime
    policy: Mapping
    goals: Mapping[int, GoalView] = field(default_factory=dict)
    claims: Mapping[int, ClaimView] = field(default_factory=dict)
    items: tuple[ItemView, ...] = ()
    keys: frozenset[str] = frozenset()
    week: str | None = None
    week_at: datetime | None = None
    brainstormed: Mapping[int, datetime] = field(default_factory=dict)
    proposals: Mapping[int, int] = field(default_factory=dict)
    versions: Mapping[int, int | None] = field(default_factory=dict)
    tasks_on: bool = False
    tasks: Mapping[int, TaskView] = field(default_factory=dict)
    frames: Mapping[str, TaskView] = field(default_factory=dict)
    approvals: Mapping[int, ApprovalView] = field(default_factory=dict)
    runs: Mapping[int, RunView] = field(default_factory=dict)
    merges: Mapping[str, tuple[MergeView, ...]] = field(default_factory=dict)
    drafts: Mapping[int, VersionView] = field(default_factory=dict)
    manual: frozenset[str] = frozenset()
    released: Mapping[str, frozenset[str]] = field(default_factory=dict)
    plans: Mapping[str, PlanSteps] = field(default_factory=dict)
    use_cases: bool = True
    backlogs: Mapping[int, tuple[Group, ...]] = field(default_factory=dict)
    srs_keys: frozenset[str] = frozenset()
    covered: Mapping[int, Cover] = field(default_factory=dict)
    gaps: Mapping[int, Gap] = field(default_factory=dict)

    def goal_of_canvas(self, canvas_id: int) -> GoalView | None:
        working = sorted(
            (goal for goal in self.goals.values() if goal.status == ACTIVE and goal.has_metric),
            key=lambda goal: (goal.rank, goal.id),
        )
        named = [goal for goal in working if goal.canvas_id == canvas_id]
        if named:
            return named[0]
        if len(working) == 1 and working[0].canvas_id is None:
            return working[0]
        return None

    def chain(self, claim_id: int) -> list[ItemView]:
        return sorted((item for item in self.items if item.claim_id == claim_id), key=lambda item: item.id)


@dataclass(frozen=True)
class WorkSpec:
    kind: str
    key: str
    goal_id: int | None
    state: str = QUEUED
    reason: str | None = None
    claim_id: int | None = None
    srs_document_id: int | None = None
    use_case: str | None = None
    srs_version: int | None = None
    task_id: int | None = None
    plan_id: str | None = None
    parent_id: int | None = None
    owner: str | None = None
    detail: Mapping = field(default_factory=dict)
    problem_id: int | None = None
    opportunity_id: int | None = None


@dataclass(frozen=True)
class Transition:
    item_id: int
    state: str
    event: str
    reason: str | None = None
    detail: Mapping = field(default_factory=dict)
    task_id: int | None = None
    plan_id: str | None = None
    failed: bool = False
    spawn: tuple[WorkSpec, ...] = ()


@dataclass(frozen=True)
class Note:
    claim_id: int
    key: str
    detail: Mapping
    comment: str | None = None
    comment_on: tuple[int, ...] = ()
    author_id: int | None = None


Effect = WorkSpec | Transition | Note


class Engine(Protocol):
    name: str

    def rules(self, event: Event, view: View) -> list[Effect]: ...

    def scheduled(self, view: View) -> list[Effect]: ...

    def reconcile(self, item: ItemView, view: View) -> Transition | None: ...
