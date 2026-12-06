"""The table of the MCP tools of a hub feature (canvas, srs, tasks, docs) and its manifest entries."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    input_schema: dict
    handler: str | None = None

    def contribution(self, module: str) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "python": f"{module}:{self.handler or self.name}",
            "input_schema": self.input_schema,
        }


class Tools:
    def __init__(self, module: str, *tools: Tool):
        self.module = module
        self._tools = {tool.name: tool for tool in tools}
        if len(self._tools) != len(tools):
            raise ValueError(f"two tools of {module} share a name")

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __getitem__(self, name: str) -> Tool:
        return self._tools[name]

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def contributions(self) -> list[dict]:
        return [tool.contribution(self.module) for tool in self]
