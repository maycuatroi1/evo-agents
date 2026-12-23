import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from evo_agents.hub.server import kg
from evo_agents.hub.server.hub_runtime import tools as runtime_tools
from evo_agents.hub.server.mcp import core as mcp_core
from evo_agents.hub.server.security import Principal
from evo_agents.kg.eval.core import HIT_K
from evo_agents.kg.serve.search import AGENT_SEARCH_LIMIT, MAX_RESULTS


def principal(*, run_id: int | None) -> Principal:
    return Principal(1, "bot", False, 1, "run" if run_id else "token", "h", run_id=run_id)


@pytest.fixture
def seen(monkeypatch):
    calls = []

    async def tool_result(state, user, project, tool, arguments, sink, **kwargs):
        calls.append(arguments)
        return {"content": [{"type": "text", "text": "ok"}]}

    monkeypatch.setattr(kg, "tool_result", tool_result)
    return calls


def mcp_call(seen_user: Principal, arguments: dict, project: str = "northwind") -> None:
    server = object.__new__(mcp_core.HubMcp)
    server.hub = SimpleNamespace(state=SimpleNamespace())
    caller = mcp_core.Caller(seen_user, project, "sink", SimpleNamespace())
    asyncio.run(server._kg(caller, "kg_search", arguments))


def test_the_limit_stays_within_what_the_eval_scores_and_the_search_allows():
    assert HIT_K <= AGENT_SEARCH_LIMIT == 5 <= MAX_RESULTS


def test_an_agent_of_a_run_asks_the_mcp_search_for_the_top_five(seen):
    mcp_call(principal(run_id=7), {"query": "export links"})
    assert seen == [{"limit": AGENT_SEARCH_LIMIT, "query": "export links"}]


def test_an_agent_that_names_a_limit_keeps_it(seen):
    mcp_call(principal(run_id=7), {"query": "export links", "limit": 12})
    assert seen == [{"limit": 12, "query": "export links"}]


def test_a_reader_that_is_no_run_keeps_the_search_default(seen):
    mcp_call(principal(run_id=None), {"query": "export links"})
    assert seen == [{"query": "export links"}]


def test_the_hub_runtime_search_asks_for_the_top_five(monkeypatch, seen):
    @asynccontextmanager
    async def connect():
        yield None

    async def principal_of(conn, run_id, worker):
        return principal(run_id=run_id)

    monkeypatch.setattr(runtime_tools, "hub_principal", principal_of)
    turn = SimpleNamespace(
        engine=SimpleNamespace(connect=connect), run_id=7, project="northwind", app_state=lambda: SimpleNamespace()
    )
    asyncio.run(runtime_tools.kg_search(turn, {"query": "export links", "repo": "lumen-api", "limit": 20}))
    assert seen == [{"query": "export links", "repo": "lumen-api", "limit": AGENT_SEARCH_LIMIT}]
