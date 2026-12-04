"""A secret-shaped value in a message of a hub chat, kept as a secret of its sender and named in the message instead.

What ``evo_agents.hub.redact`` would mask in a person's message (a password in a sentence, the value of ``NAME=``, a
provider's key, a private key in PEM: ``redact.secret_spans``) becomes a hub secret of kind env of the sender, and
the message keeps ``[secret:NAME]`` in its place (``kept_text``). NAME is ``chat-<chat>-<message>-<n>``, the n-th value
of the message, and the variable it sets in a run's environment is ``CHAT_SECRET_<chat>_<message>_<n>`` (``env_var``).
``chats.service.secrets`` on the hub writes the secrets and leases them; the run's inbox names each reference with
its variable (``inbox_lines``), and a daemon that hands the agent a message holding a reference takes the run's
leases again first. Standard library only: the worker reads ``REFERENCE`` too.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from evo_agents.hub.credentials.requests import ENV_COMMAND
from evo_agents.hub.log import MASK
from evo_agents.hub.redact import redact, secret_spans

KEEP_DAYS = 7  # a value kept from a chat message is leased to no run after this
MAX_PER_MESSAGE = 10  # the values of one message kept as secrets; the others are masked
MIN_CHARS = 6  # the shortest value kept: the shortest password a sentence gives (secret_patterns.sentence_password)
REFERENCE = re.compile(r"\[secret:(?P<name>chat-(?P<chat>[0-9]+)-(?P<message>[0-9]+)-(?P<n>[0-9]+))\]")
INBOX_LINE = "[secret:{name}] is the value {author} wrote there, in ${env_var} of this run's environment: `{command}`"


def secret_name(chat_id: int, message_id: int, n: int) -> str:
    return f"chat-{chat_id}-{message_id}-{n}"


def reference(name: str) -> str:
    return f"[secret:{name}]"


def env_var(name: str) -> str:
    """The variable the secret of a chat message named ``name`` sets: CHAT_SECRET_<chat>_<message>_<n>."""
    found = REFERENCE.fullmatch(reference(name))
    if found is None:
        raise ValueError(f"{name!r} is not the name of a chat message's secret")
    return f"CHAT_SECRET_{found['chat']}_{found['message']}_{found['n']}"


def values(text: str, max_bytes: int) -> list[str]:
    """The distinct values of ``text`` to keep as secrets, in order, at most MAX_PER_MESSAGE: each of MIN_CHARS to
    ``max_bytes`` bytes."""
    found: list[str] = []
    for start, end in secret_spans(text):
        value = text[start:end]
        if MIN_CHARS <= len(value) and len(value.encode()) <= max_bytes and value not in found:
            found.append(value)
    return found[:MAX_PER_MESSAGE]


def kept_text(text: str, names: Mapping[str, str]) -> str:
    """``text`` as the hub stores it: each value of ``names`` (value to secret name) replaced by its reference, and
    each other value ``secret_spans`` finds by ``***``, wherever it shows; then what else ``redact`` finds masked."""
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
    """The names of the secrets of chat messages that ``text`` refers to, in order, once each."""
    return list(dict.fromkeys(found["name"] for found in REFERENCE.finditer(text)))


def inbox_lines(text: str, author: str) -> str:
    """The lines a run's inbox adds under a message of ``author`` whose ``text`` refers to secrets of chat messages:
    the variable of each; empty for none."""
    lines = [
        INBOX_LINE.format(name=name, author=author, env_var=env_var(name), command=ENV_COMMAND)
        for name in references(text)
    ]
    return "\n".join(lines)
