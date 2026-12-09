"""The frame of what the agent of a triage thread does on its own, enforced in code."""

from __future__ import annotations

import re
from collections.abc import Collection

KINDS = ("step", "plan", "author")
RERUN_CAP = 2
CAUSE_CAP = 1
EDITABLE = ("verify", "what")
VERIFY_WITH_EDIT = "verify_failed"
MISSING_TOOL = "missing_tool"
OFF_PATH = re.compile(r"not on (?:this worker's|the run's) PATH", re.I)
NOT_A_COMMAND = "not runnable as a shell command"
REFUSAL = "model_refusal"

RERUN_CAUSES = {
    MISSING_TOOL: "on the worker the agent runs on, once the program is installed there",
    "rate_limit": "with another account of the owner, or another runtime",
    "account_auth": "with another account of the owner, or another runtime",
    "account_disabled": "with another account of the owner, or another runtime",
    "worker_stopped": "on a worker of the owner that is fit",
    "runtime": "on a worker or a runtime that is fit",
    "lease_lost": "on a worker of the owner that is fit",
    "network": "on the worker the run was on",
    "hub_5xx": "on the worker the run was on",
    "checkout": "on a worker that has a checkout of every repo of the run",
    VERIFY_WITH_EDIT: "after the verify or the what of a step was edited",
    "stale": "once it has ended (``triage cancel`` asks its worker to stop it), on a worker of the owner that is fit",
    "origin": "once the project lists an origin for the repo",
    "branch_mismatch": "once the run's branch holds what the worktree had",
    "push_conflict": "once the run's commits are on top of the remote branch",
}


def named_in(text: str | None, names) -> dict[str, str]:
    found = {}
    for name in names:
        if name and re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", text or ""):
            found[name] = name
    return found


SAME_WORKER = (MISSING_TOOL, "network", "hub_5xx")
PLAN_RERUN = (MISSING_TOOL, "hub_5xx", "origin", "branch_mismatch", "push_conflict", VERIFY_WITH_EDIT)
NEW_ACCOUNT = ("rate_limit", "account_auth", "account_disabled")


def lacks_program(cause: str | None, error: str | None) -> bool:
    text = error or ""
    return cause == MISSING_TOOL and OFF_PATH.search(text) is not None and NOT_A_COMMAND not in text


def clauses(verify: str) -> list[str]:
    return [part.strip() for part in re.split(r"&&|;|\n", verify) if part.strip()]


def rerun_problem(
    cause: str | None, *, inferred: bool, confirmed: bool, edited: bool, fixed: bool = False
) -> str | None:
    if cause == REFUSAL:
        return (
            "the model refused the request (model_refusal), and a rerun on the same model meets the same refusal: ask "
            "the owner with a decision whether to run the step with another model or to change the step"
        )
    if cause is None or cause not in RERUN_CAUSES:
        return (
            f"cause {cause or 'unknown'} has no automatic rerun: ask the owner with a decision, one option per thing "
            "you can do"
        )
    if cause == VERIFY_WITH_EDIT and not edited and not fixed:
        return (
            "a run that failed its verify is rerun by the agent only together with an edit of the plan "
            "(`triage plan --rerun`) or a fix of the code: when the code is wrong, fix it, push the commit onto the "
            "run's branch and rerun with --fixed COMMIT"
        )
    if inferred and not confirmed:
        return (
            f"the hub guessed cause {cause} from the error: read the run's log, and when it is right say so with "
            "--confirm-cause"
        )
    return None


def chain_problem(depth: int, causes: list[str], cause: str | None) -> str | None:
    if depth >= RERUN_CAP:
        return f"this chain of runs was rerun {depth} times already, the most ({RERUN_CAP}): ask the owner"
    if sum(1 for earlier in causes if earlier == cause) >= CAUSE_CAP:
        return f"this chain of runs was rerun once already for cause {cause}: ask the owner"
    return None


def _repo_of(step: dict) -> str | None:
    repo = step.get("repo")
    return repo if isinstance(repo, str) and repo else None


def _step_problems(was: dict, now: dict, repos: set[str]) -> list[str]:
    key = was.get("id", "?")
    problems = []
    if was.get("status") != "pending":
        problems.append(f"step {key} is {was.get('status') or 'without a status'}: only a pending step may be edited")
    if now.get("status") != was.get("status"):
        problems.append(f"step {key}: the status is not the agent's to change")
    if _repo_of(was) not in repos:
        problems.append(
            f"step {key} is a step of repo {_repo_of(was) or 'none'}, not of this run's ({', '.join(sorted(repos)) or 'none'})"
        )
    changed = {name for name in set(was) | set(now) if was.get(name) != now.get(name)}
    for name in sorted(changed - set(EDITABLE)):
        problems.append(f"step {key}: {name} is not one of {', '.join(EDITABLE)}, the only keys the agent may change")
    if "what" in changed:
        before, after = was.get("what"), now.get("what")
        if not isinstance(before, str) or not isinstance(after, str) or not after.strip():
            problems.append(f"step {key}: what stays text with some words")
        elif len(after) >= len(before):
            problems.append(f"step {key}: what is only narrowed ({len(after)} characters would replace {len(before)})")
    if "verify" in changed:
        before, after = was.get("verify"), now.get("verify")
        if not isinstance(before, str) or not isinstance(after, str):
            problems.append(f"step {key}: verify stays one command line")
        elif len(clauses(after)) < len(clauses(before)):
            problems.append(
                f"step {key}: the new verify has {len(clauses(after))} commands where the old one had "
                f"{len(clauses(before))}: dropping a check is the owner's to decide, ask"
            )
    return problems


def edit_problems(old: dict, new: dict, repos: set[str]) -> list[str]:
    problems = []
    for name in sorted((set(old) | set(new)) - {"steps"}):
        if old.get(name) != new.get(name):
            problems.append(f"{name} of the plan is not the agent's to change")
    was, now = old.get("steps"), new.get("steps")
    if not isinstance(was, list) or not isinstance(now, list) or len(was) != len(now):
        return [*problems, "the steps of the plan are not the agent's to add or remove"]
    for before, after in zip(was, now, strict=True):
        if before == after:
            continue
        if not isinstance(before, dict) or not isinstance(after, dict):
            problems.append("a step that is not a mapping cannot be edited")
            continue
        problems += _step_problems(before, after, repos)
    return problems


FAILED, STALE, ESCALATE = "failed", "stale", "escalate"
LOOP, IDLE, ROUNDS, BUDGET = "loop", "idle", "rounds", "budget"
OPS = "ops"
DRAFT = "draft"
ORCHESTRATOR_RULES = (FAILED, STALE, ESCALATE, LOOP, IDLE, ROUNDS, BUDGET, OPS, DRAFT)
LOOP_COUNT = 3
IDLE_MINUTES = {"hub": 10, "worker": 30}
IDLE_LIMITS = {"hub": "idle_minutes_hub", "worker": "idle_minutes_worker"}
ORCHESTRATOR_ACTIONS = ("answer", "reassign", "ask_owner")

RULE_TEXT = {
    FAILED: "a run or a turn of the agent failed",
    STALE: "a run of the agent stopped moving while its worker heartbeats (triage.STALE_MINUTES)",
    ESCALATE: "the agent escalated a question",
    LOOP: f"the agent received the same work {LOOP_COUNT} times in this trace (same goal or same normalized text)",
    IDLE: "the trace is open and wrote no span for longer than its idle limit",
    ROUNDS: "a turn of the agent used all its tool rounds without a final answer",
    BUDGET: "the trace reached its budget (limits.trace_runs or limits.trace_usd)",
    OPS: "a batch of the project's ops queue closed with items that wait on you",
    DRAFT: "the trace ended and a draft pull request of the agent's branch is still open, with no other one to close it for",
}

_RUN_REF = re.compile(r"#\d+|\b\d+\b")
_NOT_WORD = re.compile(r"[^\w@]+")


def normalized(text: str | None) -> str:
    found = _RUN_REF.sub(" ", (text or "").lower())
    return " ".join(_NOT_WORD.sub(" ", found).split())


def loop_of(items: list[tuple[int, str | None, str | None]]) -> list[int]:
    if not items:
        return []
    _, text, goal = items[-1]
    want_text, want_goal = normalized(text), normalized(goal)
    same = [
        span
        for span, its_text, its_goal in items
        if (want_text and normalized(its_text) == want_text) or (want_goal and normalized(its_goal) == want_goal)
    ]
    return same if len(same) >= LOOP_COUNT else []


def idle_minutes(limits: dict | None, runtime: str) -> int:
    kind = "hub" if runtime == "hub" else "worker"
    value = (limits or {}).get(IDLE_LIMITS[kind])
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else IDLE_MINUTES[kind]


def reassign_problem(
    target_kind: str | None, target: str, subject: str | None, waiting: Collection[str] = ()
) -> str | None:
    if target_kind is None:
        return f"@{target} is no agent of this system: give the work to an agent node of its spec"
    if target_kind != "agent":
        return f"@{target} is the system's {target_kind}, not an agent node: give the work to an agent"
    if subject is not None and target == subject:
        return f"@{target} is the agent this thread is about: answer it instead (`triage answer`)"
    if target in waiting:
        return (
            f"@{target} waits on the run that escalated, through its session: given this work and its wait, the two "
            "runs would wait on each other (a cycle). Answer it instead (`triage answer`), or give it to another agent"
        )
    return None
