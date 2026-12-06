"""The intake of a project: one reading of context that is vague, by a member's session (docs/problems.md). The
model; the server is evo_agents.hub.server.intake, the command line evo_agents.hub.cli.intake."""

from __future__ import annotations

import re
from collections.abc import Mapping

from evo_agents.hub import problems

STATUSES = ("open", "done")
OPEN, DONE = STATUSES
SCHEMA = "evo-intake/1"
SCHEMA_2 = "evo-intake/2"
SCHEMA_FILES = {SCHEMA: "intake", SCHEMA_2: "intake2"}
SOURCE_LABELS = ("public", "internal", "personal")  # a source labelled personal is counted, never described
MAX_SOURCES = 50
MAX_SOURCE_NAME_CHARS = 200
MAX_NOTE_CHARS = 1000
MAX_CANDIDATES = 50
MAX_PROMISES = 100
MAX_QUESTIONS = 100
MAX_OPPORTUNITIES = 50
DEMAND_SIGNALS = ("external_demand", "pull", "repeated_request", "complaint", "blocker", "workaround")
LEVERAGE_SIGNALS = (
    "reusable_asset",
    "idle_capacity",
)
MIN_INDEPENDENT_SOURCES = 2
CODE = re.compile(r"I-([1-9][0-9]{0,8})")
REF = r"^I-[1-9][0-9]{0,8}$"
SOURCE_KINDS = problems.SOURCE_KINDS


def code(number: int) -> str:
    return f"I-{number}"


def number_of(ref: str) -> int | None:
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def source_text(source: Mapping) -> str:
    name = f" {source['name']}" if source.get("name") else ""
    return f"{source['kind']} ({source['label']}){name}"
