from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.kg.service import tools as server_kg
from evo_agents.kg.tools import SIGNATURES


@pytest.mark.parametrize("tool", ["kg_status", "kg_more"])
def test_a_tool_without_graph_gets_no_default_graph(tool):
    assert not server_kg.takes_graph(tool)
    assert "graph" not in SIGNATURES[tool][0] and "branch" not in SIGNATURES[tool][0]


@pytest.mark.parametrize("tool", ["kg_search", "kg_context", "kg_node", "kg_impact", "kg_path"])
def test_a_reading_tool_takes_graph_and_branch(tool):
    assert server_kg.takes_graph(tool)
    assert {"graph", "branch"} <= SIGNATURES[tool][0]


def test_on_branch_takes_branch_out_of_the_arguments_and_main_reads_main():
    import asyncio

    found = asyncio.run(server_kg.on_branch(None, 1, {"query": "kiwi", "branch": "main"}))
    assert found == ({"query": "kiwi"}, None)
    found = asyncio.run(server_kg.on_branch(None, 1, {"query": "kiwi"}))
    assert found == ({"query": "kiwi"}, None)
    arguments, error = asyncio.run(server_kg.on_branch(None, 1, {"query": "kiwi", "branch": 3}))
    assert arguments == {"query": "kiwi"} and error.startswith("error:")


def test_an_error_read_through_the_agent_systems_graph_names_it_and_default():
    result = {"content": [{"type": "text", "text": "error: no visible node has that id"}], "isError": True}
    noted = server_kg._narrowed_note(result, "kg-m", frozenset({"evo-agents"}))
    text = noted["content"][0]["text"]
    assert text.startswith("error: no visible node has that id\n")
    assert "graph 'kg-m' of your agent system, sources evo-agents" in text and "graph='default'" in text
    assert result["content"][0]["text"] == "error: no visible node has that id"
