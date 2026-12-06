"""The secret-shaped values the person typed into a prompt of a local session, kept on this machine and never sent."""

from __future__ import annotations

import contextlib
import json
import time
from difflib import SequenceMatcher
from pathlib import Path

from evo_agents.hub.client import FILE_MODE, hub_dir
from evo_agents.infra.files import JsonFile, write_atomic

FILE = "prompt-secrets.json"
VERSION = 1
KEEP_DAYS = 7
MIN_LENGTH = 6
MIN_LINE_LENGTH = 16
MAX_PROMPT_CHARS = 100_000
MAX_VALUES = 200
_EDGE = " \t\r\n\"'`,;"


def path() -> Path:
    return hub_dir() / FILE


def _load(now: float) -> dict[str, float]:
    data = JsonFile(path()).read()
    held = data.get("values") if isinstance(data, dict) and data.get("version") == VERSION else None
    if not isinstance(held, dict):
        return {}
    return {v: float(t) for v, t in held.items() if isinstance(v, str) and isinstance(t, int | float) and t > now}


def held(*values: str | None) -> list[str]:
    try:
        return [*values, *_load(time.time())]  # type: ignore[list-item]
    except Exception:
        return list(values)


def found_in(prompt: str) -> list[str]:
    from evo_agents.hub.log import MASK
    from evo_agents.hub.redact import redact

    prompt = prompt[:MAX_PROMPT_CHARS]
    cleaned = redact(prompt)
    if cleaned == prompt:
        return []
    found: list[str] = []
    before, after = prompt.splitlines(keepends=True), cleaned.splitlines(keepends=True)
    for tag, a1, a2, b1, b2 in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        old, new = "".join(before[a1:a2]), "".join(after[b1:b2])
        if MASK not in new:
            continue
        for op, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if op in ("replace", "delete") and MASK in new[j1:j2]:
                found.append(old[i1:i2])
    values: list[str] = []
    for item in found:
        value = item.strip(_EDGE)
        if len(value) < MIN_LENGTH or not value.strip("*"):
            continue
        values.append(value)
        if "\n" in value:
            values += [line for line in (x.strip(_EDGE) for x in value.splitlines()) if len(line) >= MIN_LINE_LENGTH]
    return list(dict.fromkeys(values))


def remember(prompt: str, now: float | None = None) -> int:
    now = time.time() if now is None else now
    values = found_in(prompt)
    if not values:
        return 0
    with contextlib.suppress(OSError):
        kept = _load(now)
        until = now + KEEP_DAYS * 86400
        kept.update({value: until for value in values})
        newest = sorted(kept.items(), key=lambda item: item[1])[-MAX_VALUES:]
        target = path()
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        body = json.dumps({"version": VERSION, "values": dict(newest)}).encode()
        write_atomic(target, body, FILE_MODE)
    return len(values)
