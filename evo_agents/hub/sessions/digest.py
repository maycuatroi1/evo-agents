"""The digest of a Claude Code or Codex session that the Stop hook of the evo-hub plugin sends the hub, built on this
machine from the session's transcript. MIN_MESSAGES counts messages as the harness-engineering skill's digest does."""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from evo_agents.hub.client import FILE_MODE
from evo_agents.hub.sessions import friction
from evo_agents.hub.sessions.friction import MAX_NAME as MAX_NAME
from evo_agents.hub.sessions.friction import MAX_PROGRAMS as MAX_PROGRAMS
from evo_agents.hub.sessions.friction import MAX_SKILLS as MAX_SKILLS
from evo_agents.hub.sessions.friction import program as program
from evo_agents.infra.files import JsonFile, write_atomic
from evo_agents.infra.times import instant

MIN_MESSAGES = 6
MAX_SESSION_ID = 100
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
MAX_CWD = 4096
MAX_USER_TURNS = 40
USER_TURN_CHARS = 600
MAX_COMMANDS = 60
COMMAND_CHARS = 400
MAX_REPEATED = 20
MAX_ERRORS = 20
ERROR_CHARS = 400
MAX_FILES = 40
PATH_CHARS = 1024
MAX_TOOLS = 200
MAX_MODELS = 20
MAX_COUNT = 10**9
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
CONTEXT_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
COMPACT_BOUNDARY = "compact_boundary"
TOOL_NAME = "gen_ai.tool.name"
READ_TOOLS = frozenset({"Read"})
EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash"})
SKILL_TOOL = "Skill"
SYNTHETIC_MODEL = "<synthetic>"
# Field 8 of a thinking signature's protobuf names ``thinking`` or ``narration``: nothing else tells them apart.
NARRATION_KIND = b"B\tnarration"
SIGNATURE_HEAD = 64
SPOOL_DIRECTORY = ".evo/tool-output"
SPOOL_NOTE = re.compile(
    r"\[evo-hub: (?:this output has (?P<output>[\d,]+) characters|the read returned [\d,]+ lines \((?P<read>[\d,]+) "
    r"characters\))[^\n]*?\.evo[/\\]+tool-output[/\\]"
)
STATE_FILE = "digest-state.json"
STATE_VERSION = 1
KEEP_SECONDS = 90 * 86400
MAX_SESSIONS = 500
SWEEP_DAYS = 7

CODEX_META = "session_meta"
CODEX_SHELL_TOOL = "shell"
CODEX_PATCH_TOOL = "apply_patch"
CODEX_SEARCH_TOOL = "web_search"
CODEX_LC = ("-lc", "-c", "-ic")
CODEX_IMPORTED_TURN = "external-import-turn-"
CODEX_USAGE = {
    "output_tokens": "output_tokens",
    "cached_input_tokens": "cache_read_input_tokens",
    "cache_write_input_tokens": "cache_creation_input_tokens",
}


def _cut(text, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def is_narration(signature) -> bool:
    if not isinstance(signature, str):
        return False
    head = signature[:SIGNATURE_HEAD]
    try:
        return NARRATION_KIND in base64.b64decode(head + "=" * (-len(head) % 4))
    except (binascii.Error, ValueError):
        return False


def _role(line: dict) -> str:
    return line.get("type") or line.get("role") or ""


def _items(line: dict) -> list[dict]:
    message = line.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if content is None:
        content = line.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []


def _text(items: list[dict]) -> str:
    return "\n".join(str(item.get("text") or "") for item in items if item.get("type") == "text" and item.get("text"))


def _result_text(item: dict) -> str:
    content = item.get("content", "")
    if isinstance(content, list):
        content = " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content)


def _result_chars(item: dict) -> int:
    content = item.get("content", "")
    if isinstance(content, list):
        return sum(len(str(part.get("text") or "")) for part in content if isinstance(part, dict))
    return len(content) if isinstance(content, str) else 0


def spooled_chars(text: str) -> int | None:
    found = SPOOL_NOTE.search(text)
    if found is None:
        return None
    return min(int((found.group("output") or found.group("read")).replace(",", "")), MAX_COUNT)


def names_spool(given) -> bool:
    try:
        text = json.dumps(given, ensure_ascii=False)
    except (TypeError, ValueError):
        return False
    return SPOOL_DIRECTORY in text.replace("\\\\", "/")


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def context_tokens(usage) -> int | None:
    if not isinstance(usage, dict):
        return None
    counts = [found for found in (_count(usage.get(name)) for name in CONTEXT_KEYS) if found is not None]
    return min(sum(counts), MAX_COUNT) if counts else None


def _counted(line) -> bool:
    return isinstance(line, dict) and not line.get("isMeta") and _role(line) in ("user", "assistant")


def read_lines(path: Path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            raw = raw.strip()
            if not raw:
                continue
            try:
                yield json.loads(raw)
            except ValueError:
                continue


def _timestamp(value) -> datetime | None:
    return instant(value, UTC) if isinstance(value, str) else None


def _ranked(counts: Counter) -> list:
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


class _Tally:
    def __init__(self):
        self.messages = 0
        self.first: datetime | None = None
        self.last: datetime | None = None
        self.user_turns: list[str] = []
        self.commands: Counter = Counter()
        self.calls: Counter = Counter()
        self.failed: Counter = Counter()
        self.bash = friction.BashTally()
        self.skills = friction.SkillTally()
        self.errors: Counter = Counter()
        self.read: set[str] = set()
        self.edited: set[str] = set()
        self.tool_uses: dict[str, tuple[str, str | None]] = {}
        self.models: dict[str, str] = {}
        self.usage: dict[str, dict] = {}
        self.contexts: dict[str, int] = {}
        self.compactions: set[str] = set()
        self.result_chars: dict[str, tuple[str, int]] = {}
        self.spooled: dict[str, int] = {}
        self.spool_reads: set[str] = set()

    def add(self, line) -> None:
        if isinstance(line, dict) and line.get("type") == "system" and line.get("subtype") == COMPACT_BOUNDARY:
            if not line.get("isSidechain"):
                self.compactions.add(str(line.get("uuid") or f"line {len(self.compactions)}"))
            return
        if not _counted(line):
            return
        self.messages += 1
        at = _timestamp(line.get("timestamp"))
        if at is not None:
            self.first = at if self.first is None or at < self.first else self.first
            self.last = at if self.last is None or at > self.last else self.last
        if _role(line) == "user":
            self._user(_items(line), main=not line.get("isSidechain"))
        else:
            self._assistant(line, _items(line))

    def _user(self, items: list[dict], main: bool = True) -> None:
        text = _text(items).strip()
        if text and not text.startswith("<") and len(self.user_turns) < MAX_USER_TURNS:
            self.user_turns.append(_cut(text, USER_TURN_CHARS))
        for item in items:
            if item.get("type") == "tool_result":
                self._result(item, main)
        if main:
            self.skills.person(text)

    def _result(self, item: dict, main: bool) -> None:
        call = str(item.get("tool_use_id"))
        tool, command = self.tool_uses.get(call, ("unknown", None))
        if main:
            self._main_result(call, tool, item)
        if not item.get("is_error"):
            return
        self.failed[tool] += 1
        text = _result_text(item).strip()
        if command is not None:
            self.skills.bash(self.bash.fail(command, text))
        if tool == SKILL_TOOL:
            self.skills.load_failed(call)
        self.errors[(tool, _cut(text, ERROR_CHARS))] += 1

    def _main_result(self, call: str, tool: str, item: dict) -> None:
        self.result_chars[call] = (tool, _result_chars(item))
        before = spooled_chars(_result_text(item)) if not item.get("is_error") else None
        if before is not None:
            self.spooled[call] = before

    def _assistant(self, line: dict, items: list[dict]) -> None:
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        key = str(message.get("id") or line.get("uuid") or self.messages)
        model = message.get("model")
        if isinstance(model, str) and model and model != SYNTHETIC_MODEL:
            self.models[key] = _cut(model, MAX_NAME)
        if isinstance(message.get("usage"), dict):
            self.usage[key] = message["usage"]
        context = context_tokens(message.get("usage"))
        if context is not None and model != SYNTHETIC_MODEL and not line.get("isSidechain"):
            self.contexts[key] = context
        for item in items:
            if item.get("type") in ("tool_use", "server_tool_use"):
                self._tool_use(item, main=not line.get("isSidechain"))

    def _tool_use(self, item: dict, main: bool = True) -> None:
        tool = _cut(item.get("name") or "unknown", MAX_NAME)
        given = item.get("input") if isinstance(item.get("input"), dict) else {}
        self.calls[tool] += 1
        if main and names_spool(given):
            self.spool_reads.add(str(item.get("id")))
        command = None
        if tool in SHELL_TOOLS:
            command = str(given.get("command") or "") or None
            if command:
                self.commands[_cut(command, COMMAND_CHARS)] += 1
                self.bash.call(command)
                self.skills.bash()
        elif tool == SKILL_TOOL:
            self.skills.load(given.get("skill"), typed=False, call_id=str(item.get("id")))
        self.tool_uses[str(item.get("id"))] = (tool, command)
        path = given.get("file_path") or given.get("notebook_path")
        if isinstance(path, str) and path:
            if tool in READ_TOOLS:
                self.read.add(path)
            elif tool in EDIT_TOOLS:
                self.edited.add(_cut(path, PATH_CHARS))

    def digest(self, cwd: str) -> dict:
        totals = dict.fromkeys(USAGE_KEYS, 0)
        for counted in self.usage.values():
            for name in USAGE_KEYS:
                value = counted.get(name)
                if isinstance(value, int) and value >= 0:
                    totals[name] = min(totals[name] + value, MAX_COUNT)
        per_model = _ranked(Counter(self.models.values()))
        commands = _ranked(self.commands)
        chars: Counter = Counter()
        for tool, size in self.result_chars.values():
            chars[tool] = min(chars[tool] + size, MAX_COUNT)
        return {
            "cwd": _cut(cwd, MAX_CWD),
            "messages": min(self.messages, MAX_COUNT),
            "started_at": self.first.isoformat() if self.first else None,
            "ended_at": self.last.isoformat() if self.last else None,
            "model": per_model[0][0] if per_model else None,
            "models": [{"model": name, "messages": n} for name, n in per_model[:MAX_MODELS]],
            "usage": totals,
            "tools": [
                {TOOL_NAME: name, "calls": n, "errors": min(self.failed[name], n)}
                for name, n in _ranked(self.calls)[:MAX_TOOLS]
            ],
            "bash": self.bash.program_figures(),
            "user_turns": self.user_turns,
            "commands": [command for command, _ in commands[:MAX_COMMANDS]],
            "repeated_commands": [{"command": c, "n": n} for c, n in commands if n > 1][:MAX_REPEATED],
            "errors": [{TOOL_NAME: tool, "text": text, "n": n} for (tool, text), n in _ranked(self.errors) if text][
                :MAX_ERRORS
            ],
            "files_read": min(len(self.read), MAX_COUNT),
            "files_edited": sorted(self.edited)[:MAX_FILES],
            "peak_context_tokens": max(self.contexts.values(), default=None),
            "compactions": min(len(self.compactions), MAX_COUNT),
            "tool_result_chars": [{TOOL_NAME: name, "chars": n} for name, n in _ranked(chars)[:MAX_TOOLS]],
            **friction.digest_fields(self.bash, self.skills),
            "spool_results": min(len(self.spooled), MAX_COUNT),
            "spool_original_chars": min(sum(self.spooled.values()), MAX_COUNT),
            "spool_reads": min(len(self.spool_reads), MAX_COUNT),
        }


def is_codex(line) -> bool:
    return isinstance(line, dict) and line.get("type") == CODEX_META


class CodexTurns:
    def __init__(self):
        self.imported = 0
        self.own = 0

    def add(self, line) -> None:
        payload = line.get("payload") if isinstance(line, dict) else None
        turn = payload.get("turn_id") if isinstance(payload, dict) else None
        if isinstance(turn, str) and turn:
            if turn.startswith(CODEX_IMPORTED_TURN):
                self.imported += 1
            else:
                self.own += 1

    @property
    def only_imported(self) -> bool:
        return self.imported > 0 and self.own == 0


def _codex_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict) and part.get("text"))
    return ""


def codex_command(item: dict) -> str:
    parsed = item.get("parsed_cmd")
    if isinstance(parsed, list):
        cmds = [str(part["cmd"]) for part in parsed if isinstance(part, dict) and part.get("cmd")]
        if cmds:
            return " && ".join(cmds)
    command = item.get("command")
    if isinstance(command, list) and command:
        if len(command) >= 2 and command[-2] in CODEX_LC:
            return str(command[-1])
        return " ".join(str(word) for word in command)
    return str(command or "")


def _codex_failed(item: dict) -> bool:
    exit_code = item.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        return True
    return str(item.get("status") or "") in ("failed", "declined", "error")


class _CodexTally:
    def __init__(self):
        self.messages = 0
        self.first: datetime | None = None
        self.last: datetime | None = None
        self.user_turns: list[str] = []
        self.commands: Counter = Counter()
        self.calls: Counter = Counter()
        self.failed: Counter = Counter()
        self.bash = friction.BashTally()
        self.skills = friction.SkillTally()
        self.errors: Counter = Counter()
        self.edited: set[str] = set()
        self.models: Counter = Counter()
        self.totals: dict = dict.fromkeys(USAGE_KEYS, 0)
        self.peak: int | None = None
        self.compactions: set[str] = set()
        self.chars: Counter = Counter()
        self.spool_reads = 0

    def add(self, line) -> None:
        if not isinstance(line, dict):
            return
        at = _timestamp(line.get("timestamp"))
        if at is not None:
            self.first = at if self.first is None or at < self.first else self.first
            self.last = at if self.last is None or at > self.last else self.last
        kind = line.get("type")
        payload = line.get("payload") if isinstance(line.get("payload"), dict) else {}
        if kind == "turn_context":
            model = payload.get("model")
            if isinstance(model, str) and model:
                self.models[_cut(model, MAX_NAME)] += 1
        elif kind == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
            named = friction.codex_skill(_codex_text(payload.get("content")))
            if named is not None:
                self.skills.load(named, typed=True)
        elif kind == "event_msg":
            inner = payload.get("type")
            if inner == "token_count":
                self._tokens(payload.get("info") or {})
            elif inner == "item_completed":
                self._item(payload.get("item") or {})
            elif inner == "turn_aborted" and payload.get("reason") == "interrupted":
                self.skills.interrupt()

    def _tokens(self, info: dict) -> None:
        last = info.get("last_token_usage")
        if isinstance(last, dict):
            value = _count(last.get("input_tokens"))
            if value:
                self.peak = value if self.peak is None else max(self.peak, value)
        total = info.get("total_token_usage")
        if isinstance(total, dict):
            cached = _count(total.get("cached_input_tokens")) or 0
            fresh = max((_count(total.get("input_tokens")) or 0) - cached, 0)  # as Claude Code counts input apart
            mapped = {"input_tokens": fresh, **{dst: _count(total.get(src)) or 0 for src, dst in CODEX_USAGE.items()}}
            for key, found in mapped.items():
                self.totals[key] = min(max(self.totals[key], found), MAX_COUNT)

    def _item(self, item: dict) -> None:
        kind = item.get("type")
        if kind == "UserMessage":
            self.messages += 1
            text = _codex_text(item.get("content")).strip()
            if text and not text.startswith("<"):
                self.skills.turn(text)
                if len(self.user_turns) < MAX_USER_TURNS:
                    self.user_turns.append(_cut(text, USER_TURN_CHARS))
        elif kind == "AgentMessage":
            self.messages += 1
        elif kind == "CommandExecution":
            self._command(item)
        elif kind == "McpToolCall":
            self._mcp(item)
        elif kind == "FileChange":
            self._file(item)
        elif kind == "WebSearch":
            self.messages += 1
            self.calls[CODEX_SEARCH_TOOL] += 1
        elif kind == "ContextCompaction":
            self.compactions.add(str(item.get("id") or f"item {len(self.compactions)}"))

    def _command(self, item: dict) -> None:
        self.messages += 1
        self.calls[CODEX_SHELL_TOOL] += 1
        failed = _codex_failed(item)
        command = codex_command(item).strip()
        if names_spool(command):
            self.spool_reads += 1
        output = str(item.get("aggregated_output") or "")
        if command:
            self.commands[_cut(command, COMMAND_CHARS)] += 1
            self.bash.call(command)
            self.skills.bash()
            if failed:
                code = item.get("exit_code") if isinstance(item.get("exit_code"), int) else None
                self.skills.bash(self.bash.fail(command, output, code))
        self.chars[CODEX_SHELL_TOOL] = min(self.chars[CODEX_SHELL_TOOL] + len(output), MAX_COUNT)
        if failed:
            self.failed[CODEX_SHELL_TOOL] += 1
            self.errors[(CODEX_SHELL_TOOL, _cut(output.strip(), ERROR_CHARS))] += 1

    def _mcp(self, item: dict) -> None:
        self.messages += 1
        server, name = item.get("server"), item.get("tool")
        tool = _cut(f"mcp__{server}__{name}" if server else f"mcp__{name}", MAX_NAME)
        self.calls[tool] += 1
        content = item.get("result")
        text = _codex_text(content.get("content")) if isinstance(content, dict) else _codex_text(content)
        self.chars[tool] = min(self.chars[tool] + len(text), MAX_COUNT)
        if _codex_failed(item):
            self.failed[tool] += 1
            self.errors[(tool, _cut(text.strip(), ERROR_CHARS))] += 1

    def _file(self, item: dict) -> None:
        self.messages += 1
        self.calls[CODEX_PATCH_TOOL] += 1
        changes = item.get("changes")
        if isinstance(changes, dict):
            for path in changes:
                if isinstance(path, str) and path:
                    self.edited.add(_cut(path, PATH_CHARS))
        if _codex_failed(item):
            self.failed[CODEX_PATCH_TOOL] += 1

    def digest(self, cwd: str) -> dict:
        per_model = _ranked(self.models)
        commands = _ranked(self.commands)
        return {
            "cwd": _cut(cwd, MAX_CWD),
            "messages": min(self.messages, MAX_COUNT),
            "started_at": self.first.isoformat() if self.first else None,
            "ended_at": self.last.isoformat() if self.last else None,
            "model": per_model[0][0] if per_model else None,
            "models": [{"model": name, "messages": n} for name, n in per_model[:MAX_MODELS]],
            "usage": dict(self.totals),
            "tools": [
                {TOOL_NAME: name, "calls": n, "errors": min(self.failed[name], n)}
                for name, n in _ranked(self.calls)[:MAX_TOOLS]
            ],
            "bash": self.bash.program_figures(),
            "user_turns": self.user_turns,
            "commands": [command for command, _ in commands[:MAX_COMMANDS]],
            "repeated_commands": [{"command": c, "n": n} for c, n in commands if n > 1][:MAX_REPEATED],
            "errors": [{TOOL_NAME: tool, "text": text, "n": n} for (tool, text), n in _ranked(self.errors) if text][
                :MAX_ERRORS
            ],
            "files_read": 0,  # Codex reads files through the shell, which the commands already hold
            "files_edited": sorted(self.edited)[:MAX_FILES],
            "peak_context_tokens": self.peak,
            "compactions": min(len(self.compactions), MAX_COUNT),
            "tool_result_chars": [{TOOL_NAME: name, "chars": n} for name, n in _ranked(self.chars)[:MAX_TOOLS]],
            **friction.digest_fields(self.bash, self.skills),
            "spool_results": 0,
            "spool_original_chars": 0,
            "spool_reads": min(self.spool_reads, MAX_COUNT),
        }


def build(transcript: Path, cwd: str) -> dict | None:
    tally: _Tally | _CodexTally = _Tally()
    decided = False
    try:
        for line in read_lines(transcript):
            if not decided:
                decided = True
                if is_codex(line):
                    tally = _CodexTally()
            tally.add(line)
    except OSError:
        return None
    return tally.digest(cwd) if tally.messages >= MIN_MESSAGES else None


def head(transcript: Path, enough: int = MIN_MESSAGES) -> tuple[int, str | None]:
    found, cwd = 0, None
    try:
        for line in read_lines(transcript):
            if cwd is None and isinstance(line, dict):
                given = line.get("cwd")
                cwd = given if isinstance(given, str) and os.path.isabs(given) else None
            if found < enough and _counted(line):
                found += 1
            if found >= enough and cwd is not None:
                break
    except OSError:
        return 0, None
    return found, cwd


def fingerprint(digest: dict) -> str:
    return hashlib.sha256(json.dumps(digest, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class DigestState:
    def __init__(self, directory: Path, hub_url: str):
        self.path = directory / STATE_FILE
        self.hub_url = hub_url

    def _read(self) -> dict:
        data = JsonFile(self.path).read()
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION or not isinstance(data.get("hubs"), dict):
            return {"version": STATE_VERSION, "hubs": {}}
        return data

    def sessions(self) -> dict[str, dict]:
        held = self._read()["hubs"].get(self.hub_url)
        found = held.get("sessions") if isinstance(held, dict) else None
        return {key: entry for key, entry in (found or {}).items() if isinstance(entry, dict)}

    def get(self, session_id: str) -> dict | None:
        return self.sessions().get(session_id)

    def put(self, session_id: str, entry: dict, now: float | None = None) -> None:
        now = time.time() if now is None else now
        data = self._read()
        held = data["hubs"].setdefault(self.hub_url, {})
        if not isinstance(held, dict):
            held = data["hubs"][self.hub_url] = {}
        sessions = held.get("sessions") if isinstance(held.get("sessions"), dict) else {}
        sessions[session_id] = {**entry, "at": now}
        kept = sorted(
            (item for item in sessions.items() if isinstance(item[1], dict)),
            key=lambda item: item[1].get("at") or 0,
            reverse=True,
        )
        held["sessions"] = {
            key: value for key, value in kept[:MAX_SESSIONS] if now - (value.get("at") or 0) < KEEP_SECONDS
        }
        self._write(data)

    def _write(self, data: dict) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(self.path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode(), FILE_MODE)

    def waiting(self, besides: str, limit: int) -> list[tuple[str, dict]]:
        found = [
            (key, entry)
            for key, entry in self.sessions().items()
            if key != besides and entry.get("pending") and isinstance(entry.get("transcript"), str)
        ]
        return sorted(found, key=lambda item: item[1].get("at") or 0)[:limit]

    def swept(self) -> dict[str, list]:
        held = self._read()["hubs"].get(self.hub_url)
        found = held.get("swept") if isinstance(held, dict) else None
        return {key: mark for key, mark in (found or {}).items() if isinstance(mark, list) and len(mark) == 2}

    def note_swept(self, seen: dict[str, list], since: float) -> None:
        data = self._read()
        held = data["hubs"].setdefault(self.hub_url, {})
        if not isinstance(held, dict):
            held = data["hubs"][self.hub_url] = {}
        merged = {**self.swept(), **seen}
        held["swept"] = {
            key: mark for key, mark in merged.items() if isinstance(mark[1], (int, float)) and mark[1] >= since
        }
        self._write(data)
