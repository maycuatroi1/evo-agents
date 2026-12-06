"""The kg_* tools of a session as commands, and the one table that registers them with their MCP schemas."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import ClassVar

from evo_agents.kg.refs import arguments
from evo_agents.kg.serve.text import NodeText
from evo_agents.kg.serve.view import SessionView, ToolError
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.tools import SIGNATURES, TOOLS
from evo_agents.kg.visibility import Visibility

SCHEMAS = {tool["name"]: tool for tool in TOOLS}


class Tool:
    name: ClassVar[str] = ""
    schema: ClassVar[dict | None] = None

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if "name" in cls.__dict__:
            cls.schema = SCHEMAS.get(cls.name)

    def __init__(self, session: SessionView):
        self.session = session
        self.text = NodeText(session)

    @property
    def visibility(self) -> Visibility:
        return self.session.visibility

    def store(self) -> SnapshotView:
        return self.session.store()

    def prepare(self, args: dict) -> dict:
        if self.name in SIGNATURES:
            args = arguments(self.name, args, *SIGNATURES[self.name])
        else:
            args = dict(args)
        if args.pop("branch", None) not in (None, "", "main"):
            raise ToolError("draft graph branches are read on the hub, which resolves them before a session")
        deprecated = bool(args.pop("deprecated", False))
        scope = self.session.named_scope(args.pop("graph", None))
        self.session.visibility = self.visibility.asking(deprecated=deprecated, scope=scope)
        return args

    def run(self, **args) -> tuple[str, dict]:
        raise NotImplementedError

    def held(self) -> frozenset[str] | None:
        return None


class Answered(Tool):
    def prepare(self, args: dict) -> dict:
        return {}

    def run(self, **args) -> tuple[str, dict]:
        text, data = self.session.answered
        return text, data

    def held(self) -> frozenset[str] | None:
        return getattr(self.session, "held", None)


ToolMaker = Callable[[SessionView], Tool]


class ToolTable(Mapping[str, ToolMaker]):
    def __init__(self, tools: Mapping[str, ToolMaker]):
        for name, tool in tools.items():
            if not name or (isinstance(tool, type) and issubclass(tool, Tool) and tool.name not in ("", name)):
                raise ValueError(f"tool {tool!r} is registered as {name!r}, not by its own name")
        self._tools = dict(tools)

    @classmethod
    def of(cls, *tools: type[Tool]) -> ToolTable:
        return cls({tool.name: tool for tool in tools})

    def with_(self, *tools: type[Tool], **named: ToolMaker) -> ToolTable:
        return ToolTable({**self._tools, **{tool.name: tool for tool in tools}, **named})

    def schemas(self) -> list[dict]:
        return [tool.schema for tool in self._tools.values() if getattr(tool, "schema", None) is not None]

    def __getitem__(self, name: str) -> ToolMaker:
        return self._tools[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._tools)

    def __len__(self) -> int:
        return len(self._tools)
