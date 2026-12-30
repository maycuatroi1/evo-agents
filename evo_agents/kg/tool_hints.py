"""Titles and read-only annotations of the kg_* tools: shared by the CLI catalog and the hub's."""

from __future__ import annotations

TITLES = {
    "kg_search": "Search the knowledge graph",
    "kg_context": "Read a knowledge graph neighbourhood",
    "kg_node": "Read a knowledge graph node",
    "kg_status": "Read the knowledge graph status",
    "kg_more": "Page through a knowledge graph answer",
    "kg_path": "Trace a path in the knowledge graph",
    "kg_impact": "List what a change impacts",
}

READ_ONLY_HINTS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
TITLE_ONLY = frozenset({"kg_more"})


def with_hints(tool: dict) -> dict:
    name = tool["name"]
    found = {**tool, "title": TITLES[name]}
    return found if name in TITLE_ONLY else {**found, "annotations": dict(READ_ONLY_HINTS)}
