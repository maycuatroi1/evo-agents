"""What the Loop makes of the backlog of a goal that aims at an SRS document: one build per group. Pure."""

from __future__ import annotations

from evo_agents.hub.server.loop.model import ACTIVE, BUILD, QUEUED, SRS_BUILD, View, WorkSpec
from evo_agents.hub.srs.backlog import Group


def build_key(document_id: int, group: Group, round_: int) -> str:
    return f"{SRS_BUILD}{document_id}:{group.key}:{round_}"


def next_round(keys: frozenset[str], document_id: int, group: Group) -> int:
    prefix = f"{SRS_BUILD}{document_id}:{group.key}:"
    made = [key[len(prefix) :] for key in keys if key.startswith(prefix)]
    return 1 + sum(1 for rest in made if rest.isdigit())


def srs_builds(view: View) -> list[WorkSpec]:
    found: list[WorkSpec] = []
    for goal in sorted(view.goals.values(), key=lambda goal: (goal.rank, goal.id)):
        if goal.status != ACTIVE or goal.srs_document_id is None:
            continue
        for group in view.backlogs.get(goal.id, ()):
            round_ = next_round(view.srs_keys, goal.srs_document_id, group)
            detail = {
                "backlog": {
                    "document_id": goal.srs_document_id,
                    "group": group.key,
                    "title": group.title,
                    "round": round_,
                    "use_cases": [
                        {"code": case.ref, "title": case.title, "version": case.version}
                        | ({"repo": case.repo} if case.repo else {})
                        for case in group.use_cases
                    ],
                }
            }
            key = build_key(goal.srs_document_id, group, round_)
            found.append(WorkSpec(BUILD, key, goal.id, QUEUED, srs_document_id=goal.srs_document_id, detail=detail))
    return found


__all__ = ["build_key", "next_round", "srs_builds"]
