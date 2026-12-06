"""The shape of a probe of a Curator's change, read the same way by the hub and by the worker.
docs/curator.md, "Probes", has the design."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from math import comb
from pathlib import PurePosixPath

from evo_agents.hub.curator import replay
from evo_agents.hub.verify_words import programs, shell_problem

STATES = ("active", "retired")
SOURCES = ("proposal", "review", "admin", "plugin")
PLUGIN = "plugin"
MAX_TASK_BYTES = 16 * 1024
MAX_VERIFY_CHARS = replay.MAX_VERIFY_CHARS
MAX_NOTE_CHARS = 2000
MAX_REPO_CHARS = 200
MAX_REF_CHARS = 200
REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$")
MAX_ARM_FILES = 50
MAX_ARMS_BYTES = 512 * 1024
SETTINGS_FILE = ".claude/settings.json"
HOOKS_DIR = ".claude/hooks"
DEFAULT_K = 3
MAX_K = 10
MAX_MODELS = 10
MAX_WEEK_BUDGET_USD = 7000.0

ARMS = ("on", "off")
ARMS_AT_TIP = "tip"
ARMS_AT_CHANGE = "change"
ARMS_AT = (ARMS_AT_TIP, ARMS_AT_CHANGE)
RUN_STATES = ("queued", "running", "done", "stale", "failed", "unmeasured")
PROBE_ATTEMPTS = 2
MAX_REASON_CHARS = 2000
MAX_COMMANDS = 200
MAX_COMMAND_CHARS = 2000
MAX_FILES = 500
PROBE_KEY_HEADER = "X-Evo-Probe-Key"
TRACE_ENV = "EVO_PROBE_TRACE"
CLAUDE_CODE = "claude-code"

STATUSES = ("holds", "recurring", "not_reproduced", "stale", "unmeasured")
FLAGGED = ("recurring", "not_reproduced", "stale", "unmeasured")
MAX_REPORT_WEEKS = 52


def week_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def placed_paths(paths: Iterable[str], runtime: str) -> list[str]:
    return [path for path in probe_paths(paths) if replay.harness_path(path) or runtime == CLAUDE_CODE]


def probe_prompt(task: str, *, folder: str, harness_folder: str | None = None) -> str:
    where = f"The repository is in the folder {folder}/ of your working directory."
    if harness_folder:
        where += f" {harness_folder}/ holds files of another repository of the project that this work follows."
    return f"{where}\n\n{task}"


def probe_path(path: str) -> bool:
    if not isinstance(path, str) or not path:
        return False
    parts = PurePosixPath(path).parts
    if not parts or ".." in parts or parts[0] == "/":
        return False
    if replay.harness_path(path):
        return True
    joined = "/".join(parts)
    return joined == SETTINGS_FILE or (joined.startswith(HOOKS_DIR + "/") and len(parts) > 2)


def probe_paths(paths: Iterable[str]) -> list[str]:
    return sorted({path for path in paths if isinstance(path, str) and probe_path(path)})


def ref_problem(ref: object) -> str | None:
    if not isinstance(ref, str) or not ref:
        return "is empty"
    if len(ref) > MAX_REF_CHARS:
        return f"has {len(ref)} characters, more than {MAX_REF_CHARS}"
    if not REF.match(ref):
        return "may hold letters, digits and ._:/@- alone, and starts with a letter or a digit"
    return None


def arms_problem(on: object, off: object) -> str | None:
    if not isinstance(on, Mapping) or not isinstance(off, Mapping):
        return "each arm is a mapping of a path to the file's text"
    paths = set(on) | set(off)
    if not paths:
        return "place no file"
    for arm in (on, off):
        for path, text in arm.items():
            if not probe_path(path):
                return (
                    f"name {path!r}, which a probe arm cannot place: AGENTS.md, CLAUDE.md, a skill's file, "
                    f"{SETTINGS_FILE} or a file under {HOOKS_DIR}/"
                )
            if not isinstance(text, str):
                return f"give {path!r} a content that is no text"
    if dict(on) == dict(off):
        return "are the same: arm off must lack the rule arm on has"
    if len(paths) > MAX_ARM_FILES:
        return f"place {len(paths)} files, more than {MAX_ARM_FILES}"
    size = sum(len(text.encode()) for arm in (on, off) for text in arm.values())
    if size > MAX_ARMS_BYTES:
        return f"hold {size} bytes, more than {MAX_ARMS_BYTES}"
    return None


def verify_problem(verify: str) -> str | None:
    if not isinstance(verify, str) or not verify.strip():
        return "is empty"
    if "\n" in verify or "\r" in verify:
        return "is more than one line: a probe's verify is one shell line"
    if len(verify) > MAX_VERIFY_CHARS:
        return f"has {len(verify)} characters, more than {MAX_VERIFY_CHARS}"
    why = shell_problem(verify)
    if why is not None:
        return why
    if not programs(verify):
        return "runs no program: its first program must be a real command, not a builtin such as `true` or `exit 0`"
    return None


def arm_counts(sessions: Iterable[dict], arm: str) -> tuple[int, int]:
    found = [item for item in sessions if isinstance(item, dict) and item.get("arm") == arm]
    return len(found), sum(not item.get("passed") for item in found)


def recurrence(runs: int, failed: int, k: int) -> float | None:
    if runs <= 0:
        return None
    passed = runs - failed
    rate = comb(passed, k) / comb(runs, k) if runs >= k else (passed / runs) ** k
    return round(1 - rate, 6)


def status_of(state: str | None, on_failed: int, off_runs: int, off_failed: int) -> str:
    if state == "stale":
        return "stale"
    if state != "done":
        return "unmeasured"
    if on_failed:
        return "recurring"
    if off_runs == 0 or off_failed == 0:
        return "not_reproduced"
    return "holds"


REPEAT_WEEKS = 2
FIX_STATUS = "recurring"
REPLACE_STATUS = "not_reproduced"
STALE_STATUS = "stale"
REPLACE_STATUSES = (REPLACE_STATUS, STALE_STATUS)
MAX_ASSIGNED_TASK_BYTES = 2 * 1024


def repeated(weeks: list[dict], status: str) -> list:
    if not weeks:
        return []
    return [key for key, found in weeks[0].items() if found == status and all(w.get(key) == status for w in weeks[1:])]
