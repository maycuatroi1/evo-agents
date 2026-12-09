"""The session a connection of the shared MCP server serves: once installed, ``os.environ`` and ``os.getcwd`` answer
with the environment and the directory its shim sent, so the code of ``kg serve`` and ``hub mcp`` runs unchanged."""

from __future__ import annotations

import os
from collections.abc import Iterator, MutableMapping
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SessionContext:
    env: dict[str, str]
    cwd: str
    since: float = field(default=0.0, compare=False)


CURRENT: ContextVar[SessionContext | None] = ContextVar("evo_shared_mcp_session", default=None)


class SessionEnviron(MutableMapping[str, str]):
    def __init__(self, base: MutableMapping[str, str]):
        self.base = base

    def _data(self) -> MutableMapping[str, str]:
        session = CURRENT.get()
        return self.base if session is None else session.env

    def __getitem__(self, key: str) -> str:
        return self._data()[key]

    def __setitem__(self, key: str, value: str) -> None:
        self._data()[key] = value

    def __delitem__(self, key: str) -> None:
        del self._data()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(list(self._data()))

    def __len__(self) -> int:
        return len(self._data())

    def __repr__(self) -> str:  # values stay out of logs and tracebacks
        return f"SessionEnviron({len(self)} variables)"

    def copy(self) -> dict[str, str]:
        return dict(self._data())


def installed() -> bool:
    return isinstance(os.environ, SessionEnviron)


def install() -> None:
    if installed():
        return
    base_getcwd = os.getcwd

    def getcwd() -> str:
        session = CURRENT.get()
        return base_getcwd() if session is None else session.cwd

    os.environ = SessionEnviron(os.environ)  # type: ignore[assignment]  # noqa: B003 - reads must see the connection's session
    os.getcwd = getcwd
