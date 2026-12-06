"""A connector as a class: one run over a source, iterated for its kg/1 messages (docs/kg-protocol.md).

A failed run is held as failed rather than stopping the sync; the registry of names lives in ``connectors.registry``."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from evo_agents import __version__
from evo_agents.harness import Harness
from evo_agents.kg.protocol import hello


@dataclass
class ConnectorContext:
    project: str
    source: dict
    harness: Harness | None = None
    cursor: object = None
    env: dict[str, str] = field(default_factory=dict)
    plans: Callable | None = None

    @property
    def source_id(self) -> str:
        return self.source["id"]

    @property
    def harness_root(self) -> Path | None:
        return self.harness.root if self.harness else None


class ConfigError(ValueError):
    pass


class Connector(ABC):
    def __init__(self, ctx: ConnectorContext):
        self.ctx = ctx
        self.exception: str | None = None
        self.returncode: int | None = None
        self.stderr_tail: deque[str] = deque(maxlen=40)

    def __iter__(self) -> Iterator[dict]:
        try:
            yield from self.messages()
        except Exception as exc:
            self.exception = f"{type(exc).__name__}: {exc}"

    @abstractmethod
    def messages(self) -> Iterator[dict]: ...


class SourceConnector(Connector):
    name: ClassVar[str]

    def features(self) -> dict:
        return {}

    def messages(self) -> Iterator[dict]:
        yield hello(self.name, __version__, list_complete=True, rev_exact=True, **self.features())
        try:
            yield from self.items()
        except ConfigError as exc:
            yield {"type": "error", "failure": "config", "message": str(exc)}
            yield {"type": "closed", "status": "error", "exception": str(exc)}
            return
        yield {"type": "closed", "status": "ok"}

    @abstractmethod
    def items(self) -> Iterator[dict]: ...


class FunctionConnector(Connector):
    def __init__(self, ctx: ConnectorContext, run: Callable[[ConnectorContext], Iterable[dict]]):
        super().__init__(ctx)
        self.run = run

    def messages(self) -> Iterator[dict]:
        yield from self.run(self.ctx)
