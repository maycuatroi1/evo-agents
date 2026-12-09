"""What the messages of claude-agent-sdk say: the hub's events, background commands, context and usage limits."""

from __future__ import annotations

import base64
import dataclasses
import re
from datetime import UTC, datetime

from evo_agents.hub import outputs
from evo_agents.hub.sessions import digest
from evo_agents.worker.adapter import AgentEvent, ToolImage
from evo_agents.worker.runtimes.common import (
    first_request,
    message_chunk,
    plan,
    raw,
    thought_chunk,
    tool_call,
    tool_update,
    usage_update,
    with_parent,
)

SKIPPED_SYSTEM = frozenset({"commands_changed", "hook_started", "thinking_tokens"})
USAGE_LIMIT = re.compile(r"usage limit|hit your (?:usage )?limit|\blimit reached\b|out of extra usage", re.I)
RESET_STAMP = re.compile(r"\|\s*(\d{9,11})\b")
AUTH_FAILURE = re.compile(
    r"failed to authenticate|api error: 401\b|oauth (?:access )?token (?:is invalid|has expired|has been revoked)"
    r"|authentication_error|invalid api key",
    re.I,
)
DISABLED = re.compile(r"disabled claude (?:code|subscription)", re.I)
AUTH_CHARS = 300
TERMINAL_TASK = frozenset({"completed", "failed", "stopped", "killed"})
BACKGROUND_ID = re.compile(r"running in background with ID: ([A-Za-z0-9_-]+)")
TOOL_KINDS = {
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "edit",
    "NotebookEdit": "edit",
    "Bash": "execute",
    "BashOutput": "execute",
    "KillShell": "execute",
    "Grep": "search",
    "Glob": "search",
    "WebFetch": "fetch",
    "WebSearch": "fetch",
    "Task": "think",
    "TodoWrite": "think",
}


def text_of(content) -> str | None:
    if content is None:
        return None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [item["text"] for item in content if isinstance(item, dict) and isinstance(item.get("text"), str)]
        if parts:
            return "\n".join(parts)
        rest = [item for item in content if not (isinstance(item, dict) and item.get("type") == "image")]
        return str(rest) if rest else None
    return str(content)


def _image_of(block) -> ToolImage | None:
    source = block.get("source") if isinstance(block, dict) and block.get("type") == "image" else None
    if not isinstance(source, dict) or source.get("type") != "base64" or not isinstance(source.get("data"), str):
        return None
    try:
        media_type = outputs.check_media_type(str(source.get("media_type") or ""))
        data = base64.b64decode(source["data"], validate=True)
    except ValueError:
        return None
    return ToolImage.of(media_type, data) if data else None


def thinking_event(text: str, signature) -> AgentEvent:
    return (message_chunk if digest.is_narration(signature) else thought_chunk)(text)


def tool_result(call_id: str, status: str, content) -> AgentEvent:
    event = tool_update(call_id, status, text_of(content))
    found = (_image_of(block) for block in (content if isinstance(content, list) else []))
    images = {image.sha256: image for image in found if image is not None}
    if not images:
        return event
    links = [
        {"type": "content", "content": outputs.output_link(i.sha256, i.name, i.media_type, len(i.data))}
        for i in images.values()
    ]
    body = {**event.body, "content": [*event.body.get("content", []), *links]}
    return AgentEvent(event.kind, body, event.at, tuple(images.values()))


def _true(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


class Background:
    def __init__(self) -> None:
        self.calls: dict[str, str | None] = {}
        self.running: dict[str, str] = {}
        self.ended: dict[str, dict] = {}

    @property
    def pending(self) -> bool:
        return bool(self.calls) or bool(self.running)

    def see(self, message) -> list[str]:
        from claude_agent_sdk import types as sdk

        if isinstance(message, sdk.AssistantMessage):
            if message.parent_tool_use_id is None:
                for block in message.content:
                    if (
                        isinstance(block, sdk.ToolUseBlock)
                        and block.name == "Bash"
                        and isinstance(block.input, dict)
                        and _true(block.input.get("run_in_background"))
                    ):
                        self.calls[block.id] = None
        elif isinstance(message, sdk.UserMessage):
            self._tool_results(message)
        elif isinstance(message, sdk.SystemMessage) and isinstance(message.data, dict):
            return self._system(message.subtype, message.data)
        return []

    def _tool_results(self, message) -> None:
        from claude_agent_sdk import types as sdk

        if not isinstance(message.content, list):
            return
        blocks = [block for block in message.content if isinstance(block, sdk.ToolResultBlock)]
        extra = message.tool_use_result if isinstance(message.tool_use_result, dict) else {}
        for block in blocks:
            task = extra.get("backgroundTaskId") if len(blocks) == 1 else None
            task = task if isinstance(task, str) and task else None
            if block.tool_use_id in self.calls:
                if task is None:
                    found = BACKGROUND_ID.search(text_of(block.content) or "")
                    task = found.group(1) if found else None
                if block.is_error or task is None:
                    del self.calls[block.tool_use_id]
                    continue
                self.calls[block.tool_use_id] = task
            if task is not None and not block.is_error:
                self._start(task, None)

    def _system(self, subtype: str, data: dict) -> list[str]:
        task = data.get("task_id")
        task = task if isinstance(task, str) and task else None
        if subtype == "task_started":
            if task is not None and data.get("is_backgrounded") is True:
                if data.get("tool_use_id") in self.calls:
                    self.calls[data["tool_use_id"]] = task
                self._start(task, data.get("description"))
            return []
        if subtype == "background_tasks_changed":
            listed: dict[str, str | None] = {}
            for item in data.get("tasks") or []:
                if isinstance(item, dict) and isinstance(item.get("task_id"), str) and item["task_id"]:
                    listed[item["task_id"]] = item.get("description")
            for name, description in listed.items():
                self._start(name, description)
            return [name for name in list(self.running) if name not in listed and self._end(name, {})]
        if subtype == "task_notification" and task is not None and data.get("status") in TERMINAL_TASK:
            info = {key: data[key] for key in ("status", "summary", "output_file") if data.get(key)}
            return [task] if self._end(task, info, data.get("tool_use_id")) else []
        if subtype == "task_updated" and task is not None:
            patch = data["patch"] if isinstance(data.get("patch"), dict) else {}
            if patch.get("status") in TERMINAL_TASK:
                return [task] if self._end(task, {"status": patch["status"]}) else []
        return []

    def _start(self, task: str, description) -> None:
        if task in self.ended:
            return
        known = self.running.get(task)
        self.running[task] = description if isinstance(description, str) and description else known or ""

    def _end(self, task: str, info: dict, tool_use_id=None) -> bool:
        tracked = task in self.running or task in self.calls.values() or tool_use_id in self.calls
        description = self.running.pop(task, None)
        for call, known in list(self.calls.items()):
            if known == task or call == tool_use_id:
                del self.calls[call]
        if task in self.ended:
            self.ended[task].update(info)
            return False
        if not tracked:
            return False
        self.ended[task] = {"description": description or "", **info}
        return True

    def describe(self, task: str) -> str:
        info = self.ended.get(task, {})
        line = f"- {info.get('summary') or info.get('description') or task} ({info.get('status') or 'ended'})"
        if info.get("output_file"):
            line += f"; its output is in {info['output_file']}"
        return line


def opens_turn(message) -> bool:
    from claude_agent_sdk import types as sdk

    if isinstance(message, (sdk.AssistantMessage, sdk.StreamEvent)):
        return True
    return isinstance(message, sdk.SystemMessage) and message.subtype == "init"


def unix_time(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def limit_of_text(text: str | None) -> dict | None:
    if not text or not USAGE_LIMIT.search(text):
        return None
    found = RESET_STAMP.search(text)
    resets_at = unix_time(int(found[1])) if found else None
    return {"status": "rejected", **({"resets_at": resets_at} if resets_at else {})}


def auth_failure_of(text: str | None) -> str | None:
    if not text or not AUTH_FAILURE.search(text):
        return None
    return " ".join(text.split())[:AUTH_CHARS]


def disabled_of(text: str | None) -> str | None:
    if not text or not DISABLED.search(text):
        return None
    return " ".join(text.split())[:AUTH_CHARS]


def _raw_of(message) -> dict:
    data = getattr(message, "data", None)
    if isinstance(data, dict):
        return data
    info = getattr(message, "rate_limit_info", None)
    if info is not None:
        return {"type": "rate_limit_event", "rate_limit_info": getattr(info, "raw", None) or {}}
    if dataclasses.is_dataclass(message) and not isinstance(message, type):
        return {"type": type(message).__name__, **dataclasses.asdict(message)}
    return {"type": type(message).__name__}


def context_of(message) -> int | None:
    from claude_agent_sdk import types as sdk

    if not isinstance(message, sdk.AssistantMessage) or message.parent_tool_use_id is not None:
        return None
    if message.model == digest.SYNTHETIC_MODEL:
        return None
    return digest.context_tokens(getattr(message, "usage", None))


def first_request_of(message) -> dict | None:
    if context_of(message) is None:
        return None
    usage = message.usage
    return first_request(usage.get("cache_read_input_tokens"), usage.get("cache_creation_input_tokens"))


def _block_events(block) -> list[AgentEvent]:
    from claude_agent_sdk import types as sdk

    if isinstance(block, sdk.TextBlock):
        return [message_chunk(block.text)] if block.text else []
    if isinstance(block, sdk.ThinkingBlock):
        # thinking the API keeps to itself comes with an empty text
        return [thinking_event(block.thinking, block.signature)] if block.thinking.strip() else []
    if isinstance(block, (sdk.ToolUseBlock, sdk.ServerToolUseBlock)):
        events = [tool_call(block.id, block.name, TOOL_KINDS.get(block.name, "other"), "pending", block.input)]
        todos = block.input.get("todos") if block.name == "TodoWrite" and isinstance(block.input, dict) else None
        if isinstance(todos, list):
            entries = [
                (str(t.get("content") or ""), str(t.get("status") or ""), "medium")
                for t in todos
                if isinstance(t, dict)
            ]
            events.append(plan(entries))
        return events
    if isinstance(block, (sdk.ToolResultBlock, sdk.ServerToolResultBlock)):
        status = "failed" if getattr(block, "is_error", False) else "completed"
        return [tool_result(block.tool_use_id, status, block.content)]
    return [raw({"type": "assistant", "block": dataclasses.asdict(block)})]


def parent_of(message) -> str | None:
    parent = getattr(message, "parent_tool_use_id", None)
    if parent is None and isinstance(getattr(message, "data", None), dict):
        parent = message.data.get("parent_tool_use_id")
    return parent if isinstance(parent, str) and parent else None


def events_of(message) -> list[AgentEvent]:
    parent = parent_of(message)
    return [with_parent(event, parent) for event in _events_of(message)]


def _events_of(message) -> list[AgentEvent]:
    from claude_agent_sdk import types as sdk

    events: list[AgentEvent] = []
    if isinstance(message, sdk.AssistantMessage):
        for block in message.content:
            events.extend(_block_events(block))
        if message.error:
            events.append(raw({"type": "assistant", "error": message.error}))
        return events
    if isinstance(message, sdk.UserMessage):
        if isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, sdk.ToolResultBlock):
                    status = "failed" if block.is_error else "completed"
                    events.append(tool_result(block.tool_use_id, status, block.content))
        return events
    if isinstance(message, sdk.ResultMessage):
        models = getattr(message, "model_usage", None) or None
        extra = {"numTurns": message.num_turns, "durationMs": message.duration_ms, "models": models}
        extra["session_id"] = message.session_id or None
        return [usage_update(message.usage or {}, message.total_cost_usd, **extra)]
    data = _raw_of(message)
    if data.get("type") == "system" and data.get("subtype") in SKIPPED_SYSTEM:
        return []
    return [raw(data)]
