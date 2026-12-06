"""Token budgets, estimated as UTF-8 bytes divided by BYTES_PER_TOKEN, for kg_context and the hub's handoffs and
facets."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

BYTES_PER_TOKEN = 3

CONTEXT_QUERY_SHOWN = 100
CONTEXT_NOTE_BYTES = 200
CONTEXT_LABEL_BYTES = 120
CONTEXT_MIN_LINE = 40


@dataclass(frozen=True)
class Budget:
    tokens: int

    @property
    def bytes(self) -> int:
        return self.tokens * BYTES_PER_TOKEN

    @staticmethod
    def tokens_in(size: int) -> int:
        return math.ceil(size / BYTES_PER_TOKEN)

    @classmethod
    def tokens_of(cls, text: str) -> int:
        return cls.tokens_in(len(text.encode()))


def line_size(line: str) -> int:
    return len(line.encode("utf-8")) + 1


@dataclass
class Room:
    size: int
    used: int = 0
    nodes: dict[str, dict] = field(default_factory=dict)
    edges: dict[str, dict] = field(default_factory=dict)
    left_nodes: set[str] = field(default_factory=set)
    left_edges: set[str] = field(default_factory=set)
    beyond: bool = False

    def take(self, cost: int) -> bool:
        if self.used + cost > self.size:
            return False
        self.used += cost
        return True

    def take_node(self, node_id: str, node: dict, cost: int) -> bool:
        if not self.take(cost):
            return False
        self.nodes[node_id] = node
        return True

    def left(self) -> tuple[int, int]:
        return len(self.left_nodes - set(self.nodes)), len(self.left_edges - set(self.edges))

    def note(self) -> list[str]:
        nodes, edges = self.left()
        if not (nodes or edges or self.beyond):
            return []
        beyond = ", and the nodes further out" if self.beyond else ""
        return [
            f"left out by the budget: {nodes} node(s) and {edges} edge(s) it reached{beyond}; raise budget_tokens (up "
            "to 8000) or pass ids"
        ]
