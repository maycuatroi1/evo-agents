"""The baseline of a goal that aims at an SRS document: what the hub proposes of each approved use case from what
the knowledge graph shows, and how an admin's fixes apply. Pure functions the Loop, the api and the CLI share."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from evo_agents.hub.srs.backlog import DELIVERED, UNDELIVERED, UNKNOWN, UseCase, ref_key, under

PLAN_COMPLETED, STEP_DONE, COMMIT, PULL_REQUEST, CODE_COMMENT = EVIDENCE_KINDS = (
    "plan_completed",
    "step_done",
    "commit_merged",
    "pr_merged",
    "code_comment",
)
FIX_STATES = (DELIVERED, UNDELIVERED)
SET_STATES = (
    *FIX_STATES,
    UNKNOWN,
)
MAX_EVIDENCE = 5


@dataclass(frozen=True)
class Evidence:
    kind: str
    ref: str
    title: str = ""

    def as_dict(self) -> dict:
        return {"kind": self.kind, "ref": self.ref, "title": self.title}


@dataclass(frozen=True)
class Proposal:
    state: str
    evidence: tuple[Evidence, ...] = ()
    reason: str = ""


def propose(evidence: Iterable[Evidence], newer: bool) -> Proposal:
    found = tuple(evidence)
    if found:
        kinds = sorted({item.kind for item in found})
        return Proposal(DELIVERED, found[:MAX_EVIDENCE], f"the graph holds {len(found)}: {', '.join(kinds)}")
    if newer:
        return Proposal(
            UNDELIVERED, (), "approved after the baseline was confirmed, and nothing in the graph mentions it"
        )
    return Proposal(UNKNOWN, (), "approved before the baseline was confirmed, and nothing in the graph mentions it")


def fixes(
    states: Mapping[str, str],
    cases: Iterable[UseCase],
    *,
    codes: Mapping[str, str] | None = None,
    headings: Mapping[str, str] | None = None,
    unknown: str | None = None,
) -> dict[str, str]:
    held = list(cases)
    wanted = {ref_key(case.ref): case for case in held}
    out: dict[str, str] = {}
    if unknown:
        out.update({key: unknown for key, state in states.items() if state == UNKNOWN and key in wanted})
    for heading, state in (headings or {}).items():
        out.update({ref_key(case.ref): state for case in under(held, heading)})
    for code, state in (codes or {}).items():
        key = ref_key(code)
        if key not in wanted:
            raise KeyError(code)
        out[key] = state
    return out


def counts(states: Iterable[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for state in states:
        found[state] = found.get(state, 0) + 1
    return found


__all__ = [
    "CODE_COMMENT",
    "COMMIT",
    "EVIDENCE_KINDS",
    "FIX_STATES",
    "MAX_EVIDENCE",
    "PLAN_COMPLETED",
    "PULL_REQUEST",
    "SET_STATES",
    "STEP_DONE",
    "Evidence",
    "Proposal",
    "counts",
    "fixes",
    "propose",
]
