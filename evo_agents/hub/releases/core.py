"""The daily release of a project: its schedule, the check at the schedule's local time, and the cycle it opens.

Pure functions, standard library only; docs/releases.md describes the schedule, the check and the cycle."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

RELEASE_KIND = "release"
RUN_MODES = ("cut", "fix")
CYCLE_STATES = ("open", "stopped", "published", "closed")
UNFINISHED = ("open", "stopped")
CHECK_TRIGGERS = ("schedule", "manual")
CHECK_OUTCOMES = ("opened", "unchanged", "busy", "paused", "owner", "error")

DEFAULT_AT = "06:00"
DEFAULT_TIMEZONE = "Asia/Ho_Chi_Minh"
DEFAULT_TARGET_REF = "nightly"
DEFAULT_TAG_PATTERN = "v*"
DEFAULT_WORKFLOW = "release.yml"
DEFAULT_PATHS = ("evo_agents/", "plugins/", "web/", ".claude-plugin/", "pyproject.toml", "uv.lock")

CATCH_UP_MINUTES = 60
ERROR_TRIES = 3
RUNTIME = "claude-code"
RUN_MINUTES = 120
GRACE_SECONDS = 300
MAX_ATTEMPTS = 1

MAX_PATHS = 50
MAX_PATH_CHARS = 200
MAX_REF_CHARS = 200
MAX_CHECK_CHARS = 500
BASE_TAG_VARIABLE = "RELEASE_BASE_TAG"
MAX_REASON_CHARS = 2000
MAX_TITLE_CHARS = 200
SHOWN_CHECKS = 10

AT = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
TIME_ZONE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$")
TAG_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{0,50}\*$")
REF = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
WORKFLOW = re.compile(r"^[A-Za-z0-9._-]{1,100}\.ya?ml$")
PRETAG_WORKFLOW = re.compile(r"^([A-Za-z0-9._-]{1,100}\.ya?ml)?$")
# fullmatch, as $ matches before a final newline; ^ and $ stay for the API and Postgres, which lack \Z
VERSION = re.compile(r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
OBJECT_NAME = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})$")


def path_problem(path: object) -> str | None:
    if not isinstance(path, str) or not path.strip():
        return "a packaging path is a non-empty text"
    if len(path) > MAX_PATH_CHARS or CONTROL.search(path):
        return f"packaging path {path[:40]!r} is over {MAX_PATH_CHARS} characters or holds a control character"
    if path.startswith("/") or ".." in path.split("/") or "*" in path or path != path.strip():
        return f"packaging path {path!r} is not relative to the repo's root: no leading /, no .., no *, no spaces"
    return None


def paths_problem(paths: list[str]) -> str | None:
    if not paths:
        return "a release schedule names at least one packaging path"
    if len(paths) > MAX_PATHS:
        return f"a release schedule names at most {MAX_PATHS} packaging paths"
    for path in paths:
        problem = path_problem(path)
        if problem:
            return problem
    if len(set(paths)) != len(paths):
        return "the packaging paths name one path twice"
    return None


def ref_problem(ref: str) -> str | None:
    if not REF.match(ref) or ".." in ref or "//" in ref or ref.startswith("/") or ref.endswith(("/", ".lock", ".")):
        return f"{ref!r} is not a git ref name: letters, digits, . _ / -, no .., no // and no / at either end"
    return None


def check_problem(command: str) -> str | None:
    if len(command) > MAX_CHECK_CHARS or CONTROL.search(command):
        return f"the release check is one line of at most {MAX_CHECK_CHARS} characters, with no control character"
    return None


def target_refs(ref: str) -> tuple[str, ...]:
    return (ref,) if ref.startswith("refs/") else (f"refs/tags/{ref}", f"refs/heads/{ref}")


def tag_prefix(pattern: str) -> str:
    return pattern[:-1]


def tag_version(name: str, pattern: str) -> tuple[int, int, int] | None:
    prefix = tag_prefix(pattern)
    found = VERSION.fullmatch(name[len(prefix) :]) if name.startswith(prefix) else None
    return None if found is None else (int(found.group(1)), int(found.group(2)), int(found.group(3)))


def latest_tag(tags: dict[str, str], pattern: str) -> tuple[str, str] | None:
    versioned = [(tag_version(name, pattern), name) for name in tags]
    found = max(((version, name) for version, name in versioned if version is not None), default=None)
    return None if found is None else (found[1], tags[found[1]])


def under(path: str, entry: str) -> bool:
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry or path.startswith(entry + "/")


def changed_paths(base: dict[str, str], head: dict[str, str], entries: list[str]) -> list[str]:
    changed = []
    for entry in entries:
        before = {path: blob for path, blob in base.items() if under(path, entry)}
        after = {path: blob for path, blob in head.items() if under(path, entry)}
        if before != after:
            changed.append(entry)
    return changed


def due_day(local_now: datetime, at: str, catch_up: int = CATCH_UP_MINUTES) -> date | None:
    hours, minutes = (int(part) for part in at.split(":"))
    for day in (local_now.date(), local_now.date() - timedelta(days=1)):
        moment = datetime.combine(day, time(hours, minutes))
        if moment <= local_now < moment + timedelta(minutes=catch_up):
            return day
    return None


def short(commit: str | None) -> str:
    return (commit or "")[:12]


def cut_title(repo: str, base_tag: str | None, target_ref: str, target_commit: str) -> str:
    since = f" since {base_tag}" if base_tag else ""
    title = f"Release {repo}: cut {target_ref} at {short(target_commit)}{since}"
    return title[:MAX_TITLE_CHARS]


def fix_title(repo: str, red_tag: str) -> str:
    return f"Release {repo}: fix {red_tag} forward with the next patch"[:MAX_TITLE_CHARS]


def branch_fix_title(repo: str, branch: str) -> str:
    return f"Release {repo}: fix the CI of {branch} before its tag"[:MAX_TITLE_CHARS]


def run_values(*, project_id: int, owner_id: int, repo: str, title: str, budget: dict) -> dict:
    return {
        "kind": RELEASE_KIND,
        "project_id": project_id,
        "title": title,
        "dispatched_by": owner_id,
        "dispatched_via": "release",
        "pinned_worker_id": None,
        "requested_runtime": RUNTIME,
        "runtime": RUNTIME,
        "model": None,
        "mode": "headless",
        "approval": "auto",
        "timeout_s": budget["max_seconds"] + GRACE_SECONDS,
        "max_attempts": MAX_ATTEMPTS,
        "repos": [{"repo": repo}],
        "budget": budget,
    }


def run_budget() -> dict:
    return {"max_usd": None, "max_seconds": RUN_MINUTES * 60}


def clip_reason(text: str) -> str:
    return " ".join(CONTROL.sub(" ", text).split())[:MAX_REASON_CHARS] or "no reason given"
