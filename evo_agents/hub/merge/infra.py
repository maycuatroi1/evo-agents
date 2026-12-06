"""Whether a merge check failed for a reason of the hub's own machinery rather than of the pull request it judges.

docs/merge-queue.md, section Failures of the hub's own machinery, describes the causes and the hold."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from evo_agents.hub.runs import core as runs

CAUSES = NO_VERDICT, JUDGE_SETUP, JUDGE_SILENT, BASE_FAILS, NO_SECURITY = (
    "no_verdict",
    "judge_setup",
    "judge_silent",
    "base_fails",
    "no_security",
)
SETUP_CAUSES = (*runs.PREFLIGHT_CAUSES, "checkout")
TRIAGE_ROUNDS = 3
HOLD_HOURS = 6
SAID = {
    NO_VERDICT: "its judge runs ended without a verdict",
    JUDGE_SETUP: "its last judge run failed before its agent ran",
    JUDGE_SILENT: "the Judge's agent ended without a verdict",
    BASE_FAILS: "every check that failed also fails on the base branch alone",
    NO_SECURITY: "the security pass gave no result",
}


def no_verdict_cause(failure_cause: str | None) -> str:
    return JUDGE_SETUP if failure_cause in SETUP_CAUSES else NO_VERDICT


def _failed_code(code) -> bool:
    return isinstance(code, int) and not isinstance(code, bool) and code != 0


def base_failed(item: Mapping) -> bool:
    return item.get("exit_code") != 0 and _failed_code(item.get("base_exit_code"))


def unchanged(item: Mapping) -> bool:
    return base_failed(item) and _failed_code(item.get("head_exit_code"))


def without_unchanged(items: Iterable[Mapping]) -> list[dict]:
    return [{**item, "exit_code": 0} if unchanged(item) else dict(item) for item in items]


def without_base(items: Iterable[Mapping]) -> list[dict]:
    return [{**item, "exit_code": 0} if base_failed(item) else dict(item) for item in items]


def verdict_causes(
    *,
    passed: bool,
    unweighed_signs: bool,
    head_matches: bool,
    checks_ok: bool,
    checks_ok_without_base: bool,
    agent: str | None,
    judge_ok: bool,
    judge_ok_with_security: bool,
) -> list[str]:
    if passed or unweighed_signs or not head_matches:
        return []
    causes = []
    if not checks_ok:
        if not checks_ok_without_base:
            return []
        causes.append(BASE_FAILS)
    if not judge_ok:
        if agent is None:
            causes.append(JUDGE_SILENT)
        elif judge_ok_with_security:
            causes.append(NO_SECURITY)
        else:
            return []
    return causes


def said(causes: Iterable[str]) -> str:
    return "; ".join(SAID.get(cause, cause) for cause in causes)
