"""The Curator's replays: the suite of replay tasks a project's history gives, the harness of each arm, the prompt
of a replay run and its verdict. docs/curator.md, "Replays", has the design."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Iterable
from pathlib import PurePosixPath

from evo_agents.hub.handoff import commits_of
from evo_agents.hub.plans.core import step_key
from evo_agents.hub.runs.core import MAX_PROMPT_BYTES, clip

SPLITS = ("select", "holdout")
HOLDOUT_EVERY = 3
SPLIT_PURPOSE = b"evo-agents replay split"
ARMS = ("a", "b")
STATES = ("queued", "running", "done", "failed")
SOURCES = ("evidence", "run")
REPLAY_STATES = ("pr_pending", "judge_pending", "judging", "judged", "open")
DEFAULT_TASKS = 3
MAX_TASKS = 20
REPLAY_ATTEMPTS = 2
REPLAY_KEY_HEADER = "X-Evo-Replay-Key"
HARNESS_FILES = ("AGENTS.md", "CLAUDE.md")
SKILLS_DIR = "skills"
MAX_COMMITS = 20
MAX_WHAT_BYTES = 16 * 1024
MAX_TITLE_CHARS = 300
MAX_VERIFY_CHARS = 2000
MAX_REASON_CHARS = 2000
MAX_PATHS = 200
MIN_HOLDOUT = 6
MIN_SAVING = 0.10
CURATOR_PLAN_PREFIX = "curator-"
SHA = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
SHORT_SHA = re.compile(r"^[0-9a-f]{7,64}$")


def split_of(plan_id: str, key: str, secret: str) -> str:
    message = SPLIT_PURPOSE + b"\0" + f"{plan_id}#{key}".encode()
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return SPLITS[1] if int.from_bytes(digest[:8], "big") % HOLDOUT_EVERY == 0 else SPLITS[0]


def harness_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if not parts or ".." in parts:
        return False
    return parts[-1] in HARNESS_FILES or skill_dir(path) is not None


def skill_dir(path: str) -> str | None:
    parts = PurePosixPath(path).parts
    for index in range(len(parts) - 3, -1, -1):
        if parts[index] == SKILLS_DIR:
            return "/".join(parts[: index + 2])
    return None


def harness_paths(paths: Iterable[str]) -> list[str]:
    return sorted({path for path in paths if isinstance(path, str) and harness_path(path)})


def step_repo(body: dict, step: dict) -> str | None:
    if isinstance(step.get("repo"), str) and step["repo"]:
        return step["repo"]
    repos = [entry.get("repo") for entry in body.get("repos") or [] if isinstance(entry, dict)]
    return repos[0] if len(repos) == 1 and isinstance(repos[0], str) and repos[0] else None


def _one_line(value, limit: int) -> str | None:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text[:limit] if text else None


def task_of(plan_id: str, body: dict, index: int, run_commits: Iterable[str] = (), *, secret: str) -> dict | None:
    steps = body.get("steps") if isinstance(body.get("steps"), list) else []
    step = steps[index] if 0 <= index < len(steps) else None
    if plan_id.startswith(CURATOR_PLAN_PREFIX) or not isinstance(step, dict) or step.get("status") != "done":
        return None
    verify = step.get("verify")
    what = step.get("what")
    if not isinstance(verify, str) or "\n" in verify.strip() or not verify.strip() or len(verify) > MAX_VERIFY_CHARS:
        return None
    if not isinstance(what, str) or not what.strip() or len(what.encode()) > MAX_WHAT_BYTES:
        return None
    repo = step_repo(body, step)
    commits = commits_of(str(step.get("evidence") or ""))
    source = SOURCES[0]
    if not commits:
        commits, source = [sha for sha in dict.fromkeys(run_commits) if SHORT_SHA.match(sha or "")], SOURCES[1]
    if repo is None or not commits:
        return None
    return {
        "plan_id": plan_id,
        "step_key": step_key(step, index),
        "repo": repo,
        "title": _one_line(step.get("title"), MAX_TITLE_CHARS),
        "what": what.strip(),
        "verify": verify.strip(),
        "commits": commits[:MAX_COMMITS],
        "source": source,
        "split": split_of(plan_id, step_key(step, index), secret),
    }


def replay_prompt(project: str, task: dict, *, folder: str, harness_folder: str | None = None) -> str:
    lines = [
        f"You are an agent of a plan run of project {project} on the evo-agents hub, doing one step of its plan.",
        "",
        "Rules:",
        f"- The repository {task.get('repo')} is in {folder}/ under the current directory, at the commit the step "
        "starts from. Do the step there, as the step says, and leave your work in that directory: nothing you do "
        "leaves this machine, so do not push, open a pull request or ask anybody.",
        "- `evo-agents worker` commands do not work in this run: there is no plan to report to.",
        "- When the step is done, end your turn with a few lines saying what you did. The worker then runs the step's "
        "verify on your work.",
    ]
    if harness_folder:
        lines.append(f"- {harness_folder}/ holds files of another repository of the project that this work follows.")
    lines += ["", f"# Step {task.get('step_key')}: {task.get('title') or ''}".rstrip(), "", str(task.get("what") or "")]
    lines += ["", f"Verify: {task.get('verify')}"]
    return clip("\n".join(lines) + "\n", MAX_PROMPT_BYTES)


def base_of(commits: list[tuple[str, list[str], int]]) -> str | None:
    if not commits:
        return None
    oldest = min(enumerate(commits), key=lambda item: (item[1][2], item[0]))[1]
    return oldest[1][0] if oldest[1] else None


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def compare(results: Iterable[dict]) -> dict:
    arms: dict[str, dict] = {}
    both = 0
    for row in results:
        found = [row.get(f"result_{arm}") for arm in ARMS]
        both += all(isinstance(item, dict) for item in found)
        for arm, item in zip(ARMS, found, strict=True):
            if not isinstance(item, dict):
                continue
            total = arms.setdefault(arm, {"replays": 0, "passed": 0})
            total["replays"] += 1
            total["passed"] += bool(item.get("passed"))
            for key in ("cost_usd", "turns", "tool_errors", "duration_ms"):
                value = _number(item.get(key))
                if value is not None:
                    total[key] = round(total.get(key, 0) + value, 6)
            peak = _number(item.get("peak_context_tokens"))
            if peak is not None:
                total["peak_context_tokens"] = max(total.get("peak_context_tokens", 0), peak)
    empty = {"replays": 0, "passed": 0}
    shown = {arm: {**empty, **arms.get(arm, {})} for arm in ARMS}
    for total in shown.values():
        for key in ("cost_usd", "turns", "tool_errors", "duration_ms", "peak_context_tokens"):
            total.setdefault(key, None)
    return {**shown, "both": both}


def harness_only(paths: Iterable[str]) -> str | None:
    paths = sorted(set(paths))
    if not paths or not all(harness_path(path) for path in paths):
        return None
    skills = sorted({found for found in map(skill_dir, paths) if found})
    if len(skills) > 1:
        return None
    files = [path for path in paths if skill_dir(path) is None]
    named = [f"the files of skill {skills[0]}"] if skills else []
    named += [", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")] if files else []
    return " and ".join(named)


def _means(pairs: list[tuple[dict, dict]], key: str) -> tuple[float | None, float | None, float | None]:
    values = [(_number(a.get(key)), _number(b.get(key))) for a, b in pairs]
    values = [(x, y) for x, y in values if x is not None and y is not None]
    if not values:
        return None, None, None
    mean_a = round(sum(x for x, _ in values) / len(values), 6)
    mean_b = round(sum(y for _, y in values) / len(values), 6)
    return mean_a, mean_b, round(1 - mean_b / mean_a, 6) if mean_a > 0 else None


def verdict(rows: Iterable[dict], head_sha: str | None) -> dict:
    pairs = [
        (row["result_a"], row["result_b"])
        for row in rows
        if row.get("split") == SPLITS[1]
        and row.get("state") == "done"
        and isinstance(row.get("result_a"), dict)
        and isinstance(row.get("result_b"), dict)
        and head_sha is not None
        and row["result_b"].get("harness_sha") == head_sha
    ]
    arms: dict[str, dict] = {arm: {"passed": 0} for arm in ARMS}
    saving: dict[str, float | None] = {}
    for key in ("cost_usd", "turns"):
        arms["a"][key], arms["b"][key], saving[key] = _means(pairs, key)
    for index, arm in enumerate(ARMS):
        arms[arm]["passed"] = sum(bool(pair[index].get("passed")) for pair in pairs)
    paths = sorted({path for _, b in pairs for path in b.get("harness_paths") or [] if isinstance(path, str)})
    found = {"tasks": len(pairs), "head_sha": head_sha, **arms, "saving": saving, "paths": paths[:MAX_PATHS]}
    passed_a, passed_b = arms["a"]["passed"], arms["b"]["passed"]
    if len(pairs) < MIN_HOLDOUT:
        why = f"{len(pairs)} holdout task(s) replayed with both arms at the head, of the {MIN_HOLDOUT} a win needs"
        return {**found, "won": False, "reason": why}
    if passed_b != passed_a:
        word = "more" if passed_b > passed_a else "fewer"
        why = f"arm b passed {word} of the {len(pairs)} holdout tasks than arm a ({passed_b} against {passed_a})"
        return {**found, "won": passed_b > passed_a, "reason": why}
    lower = [
        f"{'cost' if key == 'cost_usd' else 'turns'} {round(share * 100, 1)}% lower"
        for key, share in saving.items()
        if share is not None and share >= MIN_SAVING
    ]
    if lower:
        why = f"arm b passed as many of the {len(pairs)} holdout tasks as arm a ({passed_b}), with a mean " + (
            " and ".join(lower)
        )
        return {**found, "won": True, "reason": why}
    why = (
        f"arm b passed as many of the {len(pairs)} holdout tasks as arm a ({passed_b}), with neither its mean cost "
        f"nor its mean turns {round(MIN_SAVING * 100)}% lower"
    )
    return {**found, "won": False, "reason": why}
