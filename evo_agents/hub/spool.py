"""The PostToolUse hook of the evo-hub plugin, which keeps a long tool result out of the model context
(``docs/hub.md``)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

THRESHOLD = 10_000
THRESHOLD_VARIABLE = "EVO_SPOOL_THRESHOLD"
READ_THRESHOLD = 40_000
READ_THRESHOLD_VARIABLE = "EVO_SPOOL_READ_THRESHOLD"
READ_HEAD = 20_000
DAYS = 7.0
DAYS_VARIABLE = "EVO_SPOOL_DAYS"
HEAD = 1_500
TAIL = 1_500
STDERR_KEEP = 2_000
BUDGET = 5.0
MAX_PAYLOAD = 32 << 20
MAX_COPY = 64 << 20
PRUNE_EVERY = 3600.0
DIRECTORY = "tool-output"
DIR_MODE = 0o700
FILE_MODE = 0o600
STAMP = ".pruned"
NAME = re.compile(r"[A-Za-z0-9_-]{1,128}")
SAVED_KEYS = ("persistedOutputPath", "persistedOutputSize")
# These cut their own text at ``evo_agents.kg.serve.core.CAP_CHARS`` and give the rest through kg_more.
SELF_LIMITED = ("mcp__plugin_evo-hub_evo-hub__", "mcp__plugin_evo-kg_evo-kg__", "mcp__evo-hub__", "mcp__evo-kg__")
HANDOFF_COMMAND = re.compile(r"\bhub\s+plan\s+handoff\b")
STDERR_NOTE = "[evo-hub: stderr cut here; all of it follows the stdout in the file the stdout names]"


def spool_root() -> Path:
    return Path.home() / ".evo" / DIRECTORY


def threshold(env: Mapping[str, str], variable: str = THRESHOLD_VARIABLE, default: int = THRESHOLD) -> int | None:
    value = env.get(variable, "").strip().lower()
    if value in ("0", "off"):
        return None
    return int(value) if value.isdigit() else default


def read_threshold(env: Mapping[str, str]) -> int | None:
    return threshold(env, READ_THRESHOLD_VARIABLE, READ_THRESHOLD)


def keep_days(env: Mapping[str, str]) -> float:
    try:
        days = float(env.get(DAYS_VARIABLE, "") or DAYS)
    except ValueError:
        return DAYS
    return days if days > 0 else DAYS


def excerpt(text: str, note: str, head: int, tail: int) -> str:
    if len(text) <= head + tail:
        return f"{text}\n\n{note}"
    start, end = text[:head], text[-tail:]
    cut = start.rfind("\n")
    if cut >= head // 2:
        start = start[:cut]
    cut = end.find("\n")
    if 0 <= cut < tail // 2:
        end = end[cut + 1 :]
    return f"{start}\n\n{note}\n\n{end}"


def head_lines(lines: list[str], head: int) -> list[str]:
    kept, used = [], 0
    for line in lines:
        if kept and used + len(line) + 1 > head:
            break
        kept.append(line[:head])
        used += len(line) + 1
    return kept


@dataclass
class Long:
    text: str
    size: int
    render: Callable[[str, int, int], object]
    lines: int | None = None
    first_line: int = 1


def _string(value) -> str:
    return value if isinstance(value, str) else ""


def _saved_copy(response: dict) -> str | None:
    path = response.get("persistedOutputPath")
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read(MAX_COPY).decode("utf-8", errors="replace")
    except OSError:
        return None


def bash(response, tool_input) -> Long | None:
    if not isinstance(response, dict) or not isinstance(response.get("stdout"), str) or response.get("isImage"):
        return None
    stdout, stderr = response["stdout"], _string(response.get("stderr"))
    if response.get("persistedOutputPath") is not None:
        stdout = _saved_copy(response)
        if stdout is None:
            return None
    kept = {key: value for key, value in response.items() if key not in SAVED_KEYS}

    def render(note: str, head: int, tail: int) -> dict:
        errors = stderr if len(stderr) <= STDERR_KEEP else excerpt(stderr, STDERR_NOTE, head // 2, tail)
        return {**kept, "stdout": excerpt(stdout, note, head, tail), "stderr": errors}

    text = stdout + (f"\n--- stderr ---\n{stderr}" if stderr else "")
    return Long(text, len(stdout) + len(stderr), render)


def read(response, tool_input) -> Long | None:
    file = response.get("file") if isinstance(response, dict) and response.get("type") == "text" else None
    if not isinstance(file, dict) or not isinstance(file.get("content"), str):
        return None
    if isinstance(tool_input, dict) and (tool_input.get("offset") is not None or tool_input.get("limit") is not None):
        return None
    lines = file["content"].split("\n")
    first = file.get("startLine") if isinstance(file.get("startLine"), int) else 1

    def render(note: str, head: int, tail: int) -> dict:
        kept = head_lines(lines, head)
        return {**response, "file": {**file, "content": "\n".join([*kept, note]), "numLines": len(kept) + 1}}

    return Long(file["content"], len(file["content"]), render, lines=len(lines), first_line=first)


def grep(response, tool_input) -> Long | None:
    if not isinstance(response, dict):
        return None
    content, names = response.get("content"), response.get("filenames")
    if isinstance(content, str) and content:
        return Long(content, len(content), lambda note, h, t: {**response, "content": excerpt(content, note, h, t)})
    if isinstance(names, list) and names and all(isinstance(name, str) for name in names):
        text = "\n".join(names)

        def render(note: str, head: int, tail: int) -> dict:
            return {**response, "filenames": excerpt(text, note, head, tail).split("\n")}

        return Long(text, len(text), render)
    return None


def web_fetch(response, tool_input) -> Long | None:
    if not isinstance(response, dict) or not isinstance(response.get("result"), str):
        return None
    text = response["result"]
    return Long(text, len(text), lambda note, h, t: {**response, "result": excerpt(text, note, h, t)})


def mcp(response, tool_input) -> Long | None:
    if isinstance(response, str):
        return Long(response, len(response), lambda note, h, t: excerpt(response, note, h, t))
    if not isinstance(response, list) or not all(isinstance(block, dict) for block in response):
        return None
    texts = [block for block in response if block.get("type") == "text" and isinstance(block.get("text"), str)]
    if not texts:
        return None
    text = "\n".join(block["text"] for block in texts)
    others = [block for block in response if block not in texts]

    def render(note: str, head: int, tail: int) -> list:
        return [{"type": "text", "text": excerpt(text, note, head, tail)}, *others]

    return Long(text, len(text), render)


HANDLERS: dict[str, Callable[..., Long | None]] = {"Bash": bash, "Read": read, "Grep": grep, "WebFetch": web_fetch}


def handler(tool_name) -> Callable[..., Long | None] | None:
    if not isinstance(tool_name, str) or tool_name.startswith(SELF_LIMITED):
        return None
    return mcp if tool_name.startswith("mcp__") else HANDLERS.get(tool_name)


def _name(value, fallback: str) -> str:
    return value if isinstance(value, str) and NAME.fullmatch(value) else fallback


def write_spool(root: Path, session: str, call: str, text: str) -> Path:
    directory = root / session
    for path in (root, directory):
        path.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        os.chmod(path, DIR_MODE)
    target = directory / f"{call}.txt"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8", errors="replace", newline="") as handle:
        handle.write(text)
    os.chmod(target, FILE_MODE)
    return target


def prune(root: Path, keep_seconds: float, now: float) -> int:
    stamp = root / STAMP
    with contextlib.suppress(OSError):
        if 0 <= now - stamp.stat().st_mtime < PRUNE_EVERY:
            return 0
    with contextlib.suppress(OSError):
        os.close(os.open(stamp, os.O_WRONLY | os.O_CREAT, FILE_MODE))
        os.utime(stamp, (now, now))
    removed = 0
    for directory in _entries(root):
        if directory.is_symlink() or not directory.is_dir():
            continue
        for path in _entries(directory):
            with contextlib.suppress(OSError):
                if path.is_file() and not path.is_symlink() and now - path.stat().st_mtime > keep_seconds:
                    path.unlink()
                    removed += 1
        with contextlib.suppress(OSError):
            directory.rmdir()
    return removed


def _entries(directory: Path) -> list[Path]:
    try:
        return list(directory.iterdir())
    except OSError:
        return []


def note(long: Long, path: Path, head: int, days: float) -> str:
    kept = f"kept {days:g} days"
    if long.lines is None:
        return (
            f"[evo-hub: this output has {long.size:,} characters and only its start and end are shown here; all of it "
            f"is in {path} ({kept}). Read it there, with offset and limit or grep, rather than running the call again.]"
        )
    lines = long.text.split("\n")
    shown = head_lines(lines, head)
    last = long.first_line + len(shown) - 1
    cut = len(shown[-1]) < len(lines[len(shown) - 1])
    return (
        f"[evo-hub: the read returned {long.lines:,} lines ({long.size:,} characters) and only lines "
        f"{long.first_line:,} to {last:,} are shown here{', the last of them cut' if cut else ''}. If you need the "
        f"rest, Read the file with offset {last if cut else last + 1} and a limit (a Read with an offset or a limit "
        f"is never cut), or see the whole read in {path} ({kept}).]"
    )


def prints_handoff(tool_name, tool_input) -> bool:
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return tool_name == "Bash" and isinstance(command, str) and HANDOFF_COMMAND.search(command) is not None


def mentions_spool(tool_input) -> bool:
    try:
        text = json.dumps(tool_input, ensure_ascii=False)
    except (TypeError, ValueError):
        return False
    return f".evo/{DIRECTORY}" in text.replace("\\\\", "/")


def post_tool_use(payload: dict, env: Mapping[str, str], now: float) -> dict | None:
    if payload.get("hook_event_name") != "PostToolUse" or "turn_id" in payload:  # Codex sends a turn_id
        return None
    name, given = payload.get("tool_name"), payload.get("tool_input")
    limit, take = threshold(env), handler(name)
    if limit is None or take is None or mentions_spool(given) or prints_handoff(name, given):
        return None
    if take is read:
        limit = read_threshold(env)
        if limit is None:
            return None
        head = tail = min(READ_HEAD, limit // 2)
    else:
        head, tail = min(HEAD, limit // 3), min(TAIL, limit // 3)
    long = take(payload.get("tool_response"), given)
    if long is None or long.size <= limit:
        return None
    session = _name(payload.get("session_id"), "session")
    path = write_spool(spool_root(), session, _name(payload.get("tool_use_id"), str(time.time_ns())), long.text)
    output = long.render(note(long, path, head, keep_days(env)), head, tail)
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": output}}
