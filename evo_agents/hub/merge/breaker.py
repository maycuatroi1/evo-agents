"""The breaker of each repo of the hub's merge queue on GitLab: when it trips and what its trip stops.

Pure functions, standard library only; docs/merge-queue.md, section The breaker, describes it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from evo_agents.hub.curator import core as curator

STATES = ARMED, TRIPPED = ("armed", "tripped")
CAUSES = (
    "uat_check",
    "prod_check",
    "rollback",
    "revert",
    "target_red",
    "reverts_in_a_row",
    "revert_rate",
    "judge_misses",
)
CAUSE_WORDS = {
    "uat_check": "a UAT check failed",
    "prod_check": "a PROD deploy or check failed",
    "rollback": "PROD was rolled back",
    "revert": "the revert of a failure cannot go on",
    "target_red": "its target branch stayed red",
    "reverts_in_a_row": "merges were reverted one after the other",
    "revert_rate": "too many of its merges were reverted",
    "judge_misses": "the Judge passed too many merges found wrong",
}
PAUSED = "paused"
PAUSED_FROM = ("ready", "rebasing", "testing")
CULPRIT_STATES = ("reverting", "reverted")
FAILED = ("failed", "none")
RED, GREEN = "failed", frozenset({"success", "manual"})
RATE_DAYS = 14
MISS_DAYS = 7
MAX_REASON_CHARS = 2000


@dataclass(frozen=True)
class Facts:
    red_minutes: float | None = None
    in_a_row: int = 0
    window: tuple[int, int] = (0, 0)
    baseline: tuple[int, int] | None = None
    new_culprit: bool = False
    misses: int = 0
    new_miss: bool = False
    failures: tuple[tuple[str, str], ...] = ()


def target_state(status: str | None) -> str | None:
    if status == RED:
        return "red"
    return "green" if status in GREEN else None


def in_a_row(merges: Iterable[tuple[str, bool, str | None]]) -> int:
    found = []
    for state, uat_passed, prod in merges:
        if state in CULPRIT_STATES:
            found.append(True)
        elif state == "done" and uat_passed and prod in (None, "passed"):
            found.append(False)
    return curator.failed_in_a_row(found)


def rate_problem(
    window: tuple[int, int], baseline: tuple[int, int] | None, *, factor: float, most: float, min_merges: int
) -> str | None:
    merges, culprits = window
    if merges == 0:
        return None
    rate = culprits / merges
    if baseline is not None and baseline[0] >= min_merges:
        base = baseline[1] / baseline[0]
        limit = factor * base
        named = f"breaker.revert_rate_factor {factor:g} times the repo's baseline {base:.0%}"
    else:
        limit = most
        named = f"breaker.revert_rate_max {most:.0%}, the repo having no baseline yet"
    if rate <= limit:
        return None
    return f"{culprits} of its {merges} merges of the last {RATE_DAYS} days were reverted ({rate:.0%}), over {named}"


def causes(facts: Facts, breaker: Mapping) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    red = breaker["target_red_minutes"]
    if facts.red_minutes is not None and facts.red_minutes > red:
        found.append(("target_red", f"its target branch has been red for {facts.red_minutes:.0f} minutes, over {red}"))
    most = breaker["reverts_in_a_row"]
    if facts.in_a_row >= most:
        found.append(("reverts_in_a_row", f"{facts.in_a_row} merges in a row were reverted (breaker.reverts_in_a_row)"))
    if facts.new_culprit:
        problem = rate_problem(
            facts.window,
            facts.baseline,
            factor=breaker["revert_rate_factor"],
            most=breaker["revert_rate_max"],
            min_merges=breaker["baseline_min_merges"],
        )
        if problem is not None:
            found.append(("revert_rate", problem))
    allowed = breaker["judge_misses_7d"]
    if facts.new_miss and facts.misses > allowed:
        why = f"the Judge passed {facts.misses} merges found wrong in {MISS_DAYS} days, over {allowed}"
        found.append(("judge_misses", why))
    found.extend(item for item in facts.failures if item[0] in CAUSES)
    rank = {cause: index for index, cause in enumerate(CAUSES)}
    return sorted(found, key=lambda item: rank[item[0]])


def failure_of(kind: str, result: str | None, iid: int | None, why: str | None, *, revert: bool) -> tuple[str, str]:
    named = f"!{iid}" if iid is not None else "a merge request"
    said = f": {why}" if why else ""
    if revert:
        return "revert", f"the revert {named} is blocked{said}"
    if kind == "revert_opened":
        return "revert", f"GitLab would not revert {named}{said}"
    if kind == "rollback":
        return "rollback", f"the hub rolled PROD back for {named}{said}"
    check = {"uat_check": "UAT check", "prod_deploy": "PROD deploy", "prod_check": "PROD check"}[kind]
    ended = "failed" if result == "failed" else "has no result"
    return ("uat_check" if kind == "uat_check" else "prod_check"), f"the {check} of {named} {ended}{said}"


def reason_of(found: list[tuple[str, str]]) -> str:
    seen: list[str] = []
    for _, why in found:
        line = " ".join(why.split())
        if line not in seen:
            seen.append(line)
    text = "; ".join(seen)
    return text if len(text) <= MAX_REASON_CHARS else text[: MAX_REASON_CHARS - 3] + "..."
