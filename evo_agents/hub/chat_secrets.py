"""A secret-shaped value in a message of a hub chat, kept as a secret of its sender and named in the message instead.

The message keeps ``[secret:NAME]`` where the value was, and a run reads the value from its environment."""

from __future__ import annotations

import re
from collections.abc import Mapping

from evo_agents.hub.credentials.requests import ENV_COMMAND
from evo_agents.hub.log import MASK
from evo_agents.hub.redact import redact, secret_spans

KEEP_DAYS = 7
ENV_PREFIX = "CHAT_SECRET_"
MAX_PER_MESSAGE = 10
MIN_CHARS = 6
REFERENCE = re.compile(r"\[secret:(?P<name>chat-(?P<chat>[0-9]+)-(?P<message>[0-9]+)-(?P<n>[0-9]+))\]")
INBOX_LINE = "[secret:{name}] is the value {author} wrote there, in ${env_var} of this run's environment: `{command}`"


def secret_name(chat_id: int, message_id: int, n: int) -> str:
    return f"chat-{chat_id}-{message_id}-{n}"


def reference(name: str) -> str:
    return f"[secret:{name}]"


def env_var(name: str) -> str:
    found = REFERENCE.fullmatch(reference(name))
    if found is None:
        raise ValueError(f"{name!r} is not the name of a chat message's secret")
    return f"{ENV_PREFIX}{found['chat']}_{found['message']}_{found['n']}"


def values(text: str, max_bytes: int) -> list[str]:
    found: list[str] = []
    for start, end in secret_spans(text):
        value = text[start:end]
        if MIN_CHARS <= len(value) and len(value.encode()) <= max_bytes and value not in found:
            found.append(value)
    return found[:MAX_PER_MESSAGE]


def kept_text(text: str, names: Mapping[str, str]) -> str:
    parts, last, found = [], 0, {}
    for start, end in secret_spans(text):
        value = text[start:end]
        found[value] = MASK if names.get(value) is None else reference(names[value])
        parts += [text[last:start], found[value]]
        last = end
    kept = "".join([*parts, text[last:]])
    for value in sorted((value for value in found if len(value) >= MIN_CHARS), key=len, reverse=True):
        kept = kept.replace(value, found[value])
    return redact(kept)


def references(text: str) -> list[str]:
    return list(dict.fromkeys(found["name"] for found in REFERENCE.finditer(text)))


def inbox_lines(text: str, author: str) -> str:
    lines = [
        INBOX_LINE.format(name=name, author=author, env_var=env_var(name), command=ENV_COMMAND)
        for name in references(text)
    ]
    return "\n".join(lines)
