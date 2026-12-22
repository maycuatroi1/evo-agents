"""What a local session spent, read from the new lines of Claude Code's transcript and sent to its run on the hub.
docs/hub.md, Local sessions, says what each hook reports."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from evo_agents.hub.sessions import digest

MAX_READ = 1 << 20
MAX_SUBAGENTS = 50
MAIN = "main"
TOKEN_KEYS = {
    "input_tokens": "inputTokens",
    "output_tokens": "outputTokens",
    "cache_read_input_tokens": "cacheReadInputTokens",
    "cache_creation_input_tokens": "cacheCreationInputTokens",
}


def _number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _files(transcript: Path) -> list[Path]:
    found = []
    with contextlib.suppress(OSError):
        found = sorted(
            (transcript.with_suffix("") / "subagents").glob("agent-*.jsonl"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )[:MAX_SUBAGENTS]
    return [*found, transcript]


def _new_lines(path: Path, offset: int) -> tuple[list[bytes], int]:
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0
        with path.open("rb") as handle:
            handle.seek(offset)
            data = handle.read(MAX_READ)
    except OSError:
        return [], offset
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    return data[: end + 1].splitlines(), offset + end + 1


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _add(models: dict, model: str, usage: dict) -> None:
    figures = models.setdefault(model, {})
    for key, name in TOKEN_KEYS.items():
        figures[name] = figures.get(name, 0) + _number(usage.get(key))
    written, details = _dict(usage.get("cache_creation")), _dict(usage.get("output_tokens_details"))
    hour = _number(written.get("ephemeral_1h_input_tokens"))
    figures["cacheCreation1hInputTokens"] = figures.get("cacheCreation1hInputTokens", 0) + hour
    figures["thinkingTokens"] = figures.get("thinkingTokens", 0) + _number(details.get("thinking_tokens"))


def _cost_state(item: dict, session_id: str) -> dict | None:
    models = item.get("modelUsage")
    cost = item.get("totalCostUSD")
    if not isinstance(models, dict) or not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost < 0:
        return None
    return {"source": "local", "scope": "total", "session_id": session_id, "cost": cost, "models": models}


class UsageReader:
    def __init__(self, session_id: str, last: dict | None = None):
        self.session_id = session_id
        self.last = last if last is not None else {}
        self.models: dict = {}
        self.ran: dict = {}
        self.bodies: list[dict] = []

    def line(self, key: str, item) -> None:
        if not isinstance(item, dict):
            return
        if item.get("type") == "cost-state" and key == MAIN:
            state = _cost_state(item, self.session_id)
            if state is not None:
                self._flush()
                self.bodies.append(state)
            return
        message = item.get("message") if item.get("type") == "assistant" else None
        if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
            return
        model, message_id = message.get("model"), message.get("id")
        if not isinstance(model, str) or not model or model == digest.SYNTHETIC_MODEL:
            return
        if key == MAIN:
            effort = item.get("effort")
            self.ran = {"model": model, **({"effort": effort} if isinstance(effort, str) and effort else {})}
        if message_id is not None and message_id == self.last.get(key):
            return
        self.last[key] = message_id
        _add(self.models, model, message["usage"])

    def _flush(self) -> None:
        if self.models:
            kept = {name: {k: v for k, v in figures.items() if v} for name, figures in self.models.items()}
            said = {"source": "local", "scope": "delta", "session_id": self.session_id, "models": kept}
            self.bodies.append({**said, **self.ran})
            self.models = {}

    def done(self) -> list[dict]:
        self._flush()
        return self.bodies


def usage_events(rec: dict, transcript: Path, session_id: str) -> list[tuple[str, dict]]:
    offsets = _dict(rec.get("usage_at"))
    reader = UsageReader(session_id, _dict(rec.get("usage_last")))
    for path in _files(transcript):
        key = MAIN if path == transcript else path.name
        lines, offsets[key] = _new_lines(path, int(offsets.get(key) or 0))
        for line in lines:
            try:
                reader.line(key, json.loads(line))
            except ValueError:
                continue
    rec["usage_at"], rec["usage_last"] = offsets, reader.last
    return [("usage_update", body) for body in reader.done()]
