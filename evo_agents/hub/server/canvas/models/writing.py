"""What a write of the plugin canvas takes, as values: who writes (``Author``, ``Writer``), one change of an edit
(``Change``) and what it did (``Outcome``), a piece of evidence to add (``EvidenceInput``), the next rev of a claim
(``NextRev``), what an import did (``Report``), and the limits the service holds a write to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from evo_agents.hub.server.canvas.models.content import Content
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess

SINK_HEADER = "X-Evo-Sink"  # evo_agents.hub.server.plans.SINK_HEADER
MAX_CLAIMS = 500  # of a canvas, archived ones included
MAX_EVIDENCE = 200  # of a claim, withdrawn ones included
ADDED_KINDS = ("interview", "experiment", "market", "doc", "simulation")  # what a person or an agent adds
MAX_CHANGES = 100  # claims one edit or undo touches
MAX_PROPOSED = 50  # proposals one call makes
MAX_OPEN = 200  # open proposals of a canvas, and the most one call rejects together
NEW_CLAIM_FIELDS = (  # what a proposed new claim may set
    "cell",
    "text",
    "confidence",
    "delivery",
    "position",
    "test_card",
    "use_cases",
    "signal_keys",
    "problems",
    "opportunities",
)
MAX_PROPOSALS = 10  # what one brainstorm proposes at most
MAX_FOCUS_CHARS = 2_000  # of the focus of a brainstorm


@dataclass(frozen=True)
class Author:
    actor: str = "person"
    user_id: int | None = None
    run_id: int | None = None
    runtime: str | None = None
    model: str | None = None
    chat_message_id: int | None = None

    def columns(self) -> dict:
        return {
            "actor": self.actor,
            "user_id": self.user_id,
            "run_id": self.run_id,
            "runtime": self.runtime,
            "model": self.model,
            "chat_message_id": self.chat_message_id,
        }


@dataclass(frozen=True)
class Writer:
    access: ProjectAccess
    author: Author
    sink: str | None = None


@dataclass(frozen=True)
class Change:
    claim: str | None = None
    base_rev: int | None = None
    values: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Outcome:
    number: int
    written: bool


@dataclass(frozen=True)
class NextRev:
    after: Content
    change: str
    reason: str
    author: Author
    undo_of: int | None = None
    baseline_id: int | None = None


@dataclass(frozen=True)
class EvidenceInput:
    kind: str
    direction: str
    summary: str
    url: str | None = None
    observed_on: date | None = None
    synthetic: bool = False
    basis: dict | None = None
    rests_on_run: bool = False
    label: dict | None = None


@dataclass
class Report:
    canvas: str
    canvas_created: bool = False
    created: list[str] = field(default_factory=list)
    edited: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    evidence: int = 0
    problems: list[dict] = field(default_factory=list)

    def warn(self, claim: str | None, message: str) -> None:
        self.problems.append({"level": "warning", "claim": claim, "message": message})
