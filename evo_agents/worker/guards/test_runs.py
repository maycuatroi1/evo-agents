"""The broad pytest runs the agent of a plan run may not start while it works."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from evo_agents.worker.guards.command_classes import SHELLS, shell_script, simple_commands

MAX_FILES = 10
MAX_SECONDS = 600
TIMEOUTS = frozenset({"timeout", "gtimeout"})
DURATION = re.compile(r"^(\d+(?:\.\d+)?)([smhd]?)$")
UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
REDIRECT = re.compile(r"^(\d*|&)(>>?|<)$")
REDIRECTED = re.compile(r"^(\d*|&)(>>?|<)\S")
VALUED = frozenset(
    {
        "-k",
        "-m",
        "-n",
        "-p",
        "-c",
        "-o",
        "-W",
        "--ignore",
        "--ignore-glob",
        "--deselect",
        "--rootdir",
        "--maxfail",
        "--durations",
        "--timeout",
        "--basetemp",
        "--confcutdir",
        "--tb",
        "--dist",
        "--numprocesses",
        "--junitxml",
        "--import-mode",
        "--log-level",
        "--color",
        "--cov",
        "--cov-report",
    }
)
NARROW = frozenset(
    {"--collect-only", "--co", "--last-failed", "--lf", "--version", "-V", "-h", "--help", "--fixtures", "--markers"}
)
MAX_WHAT = 160
REFUSAL = (
    "This plan run would run a broad test selection ({what}). Test what you changed by file or node id (at most "
    f"{MAX_FILES} files a command, no directory or glob, a `timeout` of at most {MAX_SECONDS} s), and run the step's "
    "verify once with `evo-agents worker step KEY verify`. The Judge of the merge check runs the verify of every done "
    "step again on the pull request merged with its base, and the full CI runs on the release tag: a broad run here "
    "only holds the worker. A failure of the merge check says how its checks ended; read that rather than running "
    "the suite to guess."
)


def _what(words: list[str]) -> str:
    text = " ".join(words)
    return text if len(text) <= MAX_WHAT else text[: MAX_WHAT - 3] + "..."


def _seconds(word: str) -> float | None:
    found = DURATION.match(word)
    return float(found.group(1)) * UNIT_SECONDS[found.group(2)] if found else None


def _pytest_at(words: list[str]) -> int | None:
    for index, word in enumerate(words):
        name = PurePosixPath(word).name
        if name in ("pytest", "py.test") and (index == 0 or words[index - 1] in ("-m", "run", "exec") or "/" in word):
            return index
    return None


def _allowed_seconds(words: list[str]) -> float | None:
    for index, word in enumerate(words):
        if PurePosixPath(word).name not in TIMEOUTS:
            continue
        for later in words[index + 1 :]:
            if later.startswith("-"):
                continue
            return _seconds(later)
    return None


def _selection(args: list[str]) -> tuple[list[str], bool]:
    named: list[str] = []
    narrow = False
    skip = False
    for word in args:
        if skip:
            skip = False
            continue
        if word in NARROW:
            narrow = True
        elif word in VALUED or REDIRECT.match(word):
            skip = True
        elif REDIRECTED.match(word):
            continue
        elif not word.startswith("-"):
            named.append(word)
    return named, narrow


def _broad_run(words: list[str]) -> str | None:
    at = _pytest_at(words)
    if at is None:
        return None
    found = _broad_selection(words[at + 1 :])
    if found is not None:
        return f"{found}: {_what(words)}"
    allowed = _allowed_seconds(words[:at])
    if allowed is not None and allowed > MAX_SECONDS:
        return f"a timeout of {allowed:.0f} s: {_what(words)}"
    return None


def _broad_selection(args: list[str]) -> str | None:
    named, narrow = _selection(args)
    if not named:
        return None if narrow else "the whole suite"
    if any("$" in word for word in named):
        return None
    files = set()
    for word in named:
        path = word.split("::", 1)[0]
        if any(mark in path for mark in "*?["):
            return f"the glob {path}"
        if not path.endswith(".py"):
            return f"the directory {path}"
        files.add(path)
    return f"{len(files)} test files" if len(files) > MAX_FILES else None


def broad(command: str, depth: int = 0) -> str | None:
    for words in simple_commands(command):
        if not words:
            continue
        if PurePosixPath(words[0]).name in SHELLS and depth < 3:
            script = shell_script(words)
            found = broad(script, depth + 1) if script else None
            if found:
                return found
            continue
        found = _broad_run(words)
        if found:
            return found
    return None
