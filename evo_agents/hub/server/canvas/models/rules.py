"""The rules a claim's status follows, checked on every path that changes it."""

from __future__ import annotations

from dataclasses import dataclass

from evo_agents.hub.server.canvas.models.content import CanvasError, Content, code

NOT_EVIDENCE_KINDS = ("doc", "simulation")
HUB_KINDS = ("signal", "feedback")
TESTING_NEEDS = ("hypothesis", "test", "deadline")


@dataclass(frozen=True)
class Evidence:
    id: int
    kind: str
    direction: str
    synthetic: bool
    actor: str
    confirmed: bool
    withdrawn: bool
    rests_on_run: bool = False


def not_real(evidence: Evidence) -> str | None:
    if evidence.withdrawn:
        return "it was withdrawn"
    if evidence.synthetic:
        return "it is synthetic"
    if evidence.kind in NOT_EVIDENCE_KINDS:
        return f"it is of kind {evidence.kind}"
    if evidence.actor == "agent" and not evidence.confirmed:
        return "an agent added it and no writer confirmed it"
    if evidence.actor == "hub" and evidence.kind not in HUB_KINDS:
        return f"the hub writes evidence of kind {', '.join(HUB_KINDS)} only"
    if evidence.rests_on_run:
        return "it rests on signals the agent of a run pushed, not an ingest key or a member"
    return None


def real_support(evidence: list[Evidence]) -> list[Evidence]:
    return [item for item in evidence if item.direction == "supports" and not_real(item) is None]


def _validated(number: int, evidence: list[Evidence]) -> None:
    if real_support(evidence):
        return
    supporting = [item for item in evidence if item.direction == "supports"]
    if not supporting:
        why = "no evidence supports it"
    else:
        why = "; ".join(f"evidence {item.id}: {not_real(item)}" for item in supporting)
    raise CanvasError(
        422,
        f"{code(number)} goes to validated only with real evidence that supports it (not synthetic, of a kind other "
        f"than {' or '.join(NOT_EVIDENCE_KINDS)}, not withdrawn, added by a person or confirmed by a writer, not "
        f"resting on a run's signals): {why}",
    )


def _testing(number: int, content: Content) -> None:
    card = content.test_card or {}
    lacking = [name for name in TESTING_NEEDS if not card.get(name)]
    if lacking:
        raise CanvasError(
            422,
            f"{code(number)} goes to testing only with a test card that holds a hypothesis, a test and a deadline; "
            f"it lacks {', '.join(lacking)}",
        )


def check(number: int, before: Content | None, after: Content, evidence: list[Evidence], actor: str = "person") -> None:
    moved = before is None or before.status != after.status
    if after.status == "validated" and moved and actor == "agent":
        raise CanvasError(
            403,
            f"an agent never moves {code(number)} to validated, even when a member asks: a writer does, on the web or "
            "the command line, with real evidence that supports it",
        )
    if after.status == "validated" and moved:
        _validated(number, evidence)
    card_changed = before is None or before.test_card != after.test_card
    if after.status == "testing" and (moved or card_changed):
        _testing(number, after)
