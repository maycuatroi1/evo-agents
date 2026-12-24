import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from evo_agents.hub.server import kg
from evo_agents.hub.server.hub_runtime import tools as runtime_tools
from evo_agents.hub.server.kg.service.tools import agent_arguments
from evo_agents.hub.server.mcp import core as mcp_core
from evo_agents.hub.server.security import Principal
from evo_agents.kg import settings as kg_settings
from evo_agents.kg.eval.core import HIT_K
from evo_agents.kg.serve.search import MAX_RESULTS


def principal(*, run_id: int | None) -> Principal:
    return Principal(1, "bot", False, 1, "run" if run_id else "token", "h", run_id=run_id)


@pytest.fixture
def seen(monkeypatch):
    calls = []

    async def tool_result(state, user, project, tool, arguments, sink, **kwargs):
        calls.append((arguments, kwargs.get("agent", False)))
        return {"content": [{"type": "text", "text": "ok"}]}

    monkeypatch.setattr(kg, "tool_result", tool_result)
    return calls


def mcp_call(user: Principal, arguments: dict, name: str = "kg_search") -> None:
    server = object.__new__(mcp_core.HubMcp)
    server.hub = SimpleNamespace(state=SimpleNamespace())
    caller = mcp_core.Caller(user, "northwind", "sink", SimpleNamespace())
    asyncio.run(server._kg(caller, name, arguments))


def test_the_agent_limit_is_five_and_holds_what_the_eval_scores():
    assert kg_settings.DEFAULT.agent_search_limit == 5
    assert HIT_K <= kg_settings.DEFAULT.agent_search_limit <= MAX_RESULTS
    assert kg_settings.of({"agent_search_limit": "10"}).agent_search_limit == 10
    for bad in (0, MAX_RESULTS + 1, 2.5, True):
        with pytest.raises(kg_settings.SettingsError):
            kg_settings.of({"agent_search_limit": bad})


def test_the_setting_is_a_search_key_that_needs_no_rebuild():
    assert "agent_search_limit" in kg_settings.KEYS and "agent_search_limit" not in kg_settings.BUILD_KEYS
    assert kg_settings.Tuning(agent_search_limit=10).overrides() == {"agent_search_limit": 10}


def test_the_project_limit_fills_a_search_that_names_none_and_yields_to_one_that_does():
    tuning = kg_settings.Tuning(agent_search_limit=7)
    assert agent_arguments({"query": "x"}, tuning) == {"query": "x", "limit": 7}
    assert agent_arguments({"query": "x", "limit": 12}, tuning) == {"query": "x", "limit": 12}


def test_the_mcp_search_of_a_run_is_an_agent_search(seen):
    mcp_call(principal(run_id=7), {"query": "export links"})
    assert seen == [({"query": "export links"}, True)]


def test_the_mcp_search_of_a_reader_that_is_no_run_is_not(seen):
    mcp_call(principal(run_id=None), {"query": "export links"})
    assert seen == [({"query": "export links"}, False)]


def test_other_mcp_tools_of_a_run_are_not_agent_searches(seen):
    mcp_call(principal(run_id=7), {"query": "export links"}, name="kg_context")
    assert seen == [({"query": "export links"}, False)]


def test_the_hub_runtime_search_is_an_agent_search_and_keeps_no_limit_of_the_model(monkeypatch, seen):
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
    assert seen == [({"query": "export links", "repo": "lumen-api"}, True)]
