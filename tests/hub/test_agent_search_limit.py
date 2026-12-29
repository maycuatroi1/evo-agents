import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="needs the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from fastapi import FastAPI  # noqa: E402
from starlette.requests import Request  # noqa: E402

from evo_agents.hub.mcp import tools as hub_tools  # noqa: E402
from evo_agents.hub.runs import core as runs  # noqa: E402
from evo_agents.hub.server import kg  # noqa: E402
from evo_agents.hub.server.hub_runtime import tools as runtime_tools  # noqa: E402
from evo_agents.hub.server.kg.service.tools import agent_arguments  # noqa: E402
from evo_agents.hub.server.mcp import core as mcp_core  # noqa: E402
from evo_agents.hub.server.security import Principal, RunScope  # noqa: E402
from evo_agents.kg import settings as kg_settings  # noqa: E402
from evo_agents.kg.eval.core import HIT_K  # noqa: E402
from evo_agents.kg.serve.core import TOOLS as serve_tools  # noqa: E402
from evo_agents.kg.serve.search import DEFAULTED_LIMIT, MAX_RESULTS  # noqa: E402
from evo_agents.schema import errors, validate  # noqa: E402


def principal(*, run_id: int | None, kind: str | None = None) -> Principal:
    scope = RunScope(run_id, "northwind", "member", "A1", kind=kind) if kind else None
    return Principal(1, "bot", False, 1, "run" if run_id else "token", "h", run_id=run_id, scope=scope)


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
    assert agent_arguments({"query": "x"}, tuning) == {"query": "x", "limit": 7, DEFAULTED_LIMIT: True}
    assert agent_arguments({"query": "x", "limit": 12}, tuning) == {"query": "x", "limit": 12}
    assert agent_arguments({"query": "x", "limit": 12, DEFAULTED_LIMIT: True}, tuning) == {"query": "x", "limit": 12}


def test_the_mcp_search_of_a_run_is_an_agent_search(seen):
    mcp_call(principal(run_id=7), {"query": "export links"})
    assert seen == [({"query": "export links"}, True)]


@pytest.mark.parametrize("kind", ["chat", "step", "plan", "task", "author", "question"])
def test_the_mcp_search_of_a_run_that_is_no_curator_run_is_an_agent_search(kind, seen):
    mcp_call(principal(run_id=7, kind=kind), {"query": "export links"})
    assert seen == [({"query": "export links"}, True)]


@pytest.mark.parametrize("kind", runs.CURATOR_KINDS)
def test_the_mcp_search_of_a_curator_run_is_not_an_agent_search(kind, seen):
    mcp_call(principal(run_id=7, kind=kind), {"query": "export links"})
    assert seen == [({"query": "export links"}, False)]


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


def advertised(tools) -> dict:
    return next(tool for tool in tools if tool.name == "kg_search").input_schema["properties"]["limit"]


def listed(*, bound: bool, monkeypatch):
    server = mcp_core.HubMcp(FastAPI())
    if bound:
        return asyncio.run(server._handle_list_tools(None, None)).tools
    user = SimpleNamespace(scope=None)
    state = {"principal": user, mcp_core.SESSION: SimpleNamespace(project=None)}
    ctx = SimpleNamespace(request=Request({"type": "http", "state": state}))

    async def none(*args):
        return []

    monkeypatch.setattr(server, "_read_projects", none)
    monkeypatch.setattr(mcp_core.plugin_tools, "listed_across", none)
    return asyncio.run(server._handle_list_tools(ctx, None)).tools


@pytest.mark.parametrize("bound", [True, False])
def test_the_listed_schema_names_no_default_limit_and_keeps_its_bounds(bound, monkeypatch):
    limit = advertised(listed(bound=bound, monkeypatch=monkeypatch))
    assert "default" not in limit
    assert (limit["type"], limit["minimum"], limit["maximum"]) == ("integer", 1, MAX_RESULTS)
    assert "agent_search_limit" in limit["description"] and "10" in limit["description"]
    assert "not a Curator run" in limit["description"] and "Curator runs" in limit["description"]
    assert "limit" not in next(
        tool for tool in listed(bound=bound, monkeypatch=monkeypatch) if tool.name == "kg_search"
    ).input_schema.get("required", [])


def test_the_stdio_schema_and_the_shared_dict_keep_their_default():
    assert (
        next(tool for tool in serve_tools if tool["name"] == "kg_search")["inputSchema"]["properties"]["limit"][
            "default"
        ]
        == 10
    )
    assert "default" not in hub_tools.SCHEMAS["kg_search"]["properties"]["limit"]


def filled_defaults(schema: dict, arguments: dict) -> dict:
    defaults = {k: v["default"] for k, v in schema["properties"].items() if "default" in v}
    return {**defaults, **arguments}


@pytest.mark.parametrize("project_limit", [1, 5, 7, 10, 25])
@pytest.mark.parametrize("fills_defaults", [True, False])
def test_a_client_that_fills_schema_defaults_gets_the_project_limit_as_one_that_does_not(
    project_limit, fills_defaults, monkeypatch
):
    schema = advertised_schema(monkeypatch)
    sent = filled_defaults(schema, {"query": "x"}) if fills_defaults else {"query": "x"}
    tuning = kg_settings.Tuning(agent_search_limit=project_limit)
    assert agent_arguments(sent, tuning)["limit"] == project_limit


@pytest.mark.parametrize("explicit", [1, 10, 25])
def test_an_explicit_limit_is_honoured_and_valid_under_the_listed_schema(explicit, monkeypatch):
    schema = advertised_schema(monkeypatch)
    sent = filled_defaults(schema, {"query": "x", "limit": explicit})
    assert agent_arguments(sent, kg_settings.Tuning(agent_search_limit=7))["limit"] == explicit
    assert not errors(validate(sent, schema))


@pytest.mark.parametrize("bad", [None, 0, 26, 2.5, "5"])
def test_a_null_or_out_of_range_limit_is_still_refused(bad, monkeypatch):
    schema = advertised_schema(monkeypatch)
    assert errors(validate({"query": "x", "limit": bad}, schema))


def advertised_schema(monkeypatch) -> dict:
    tool = next(t for t in listed(bound=True, monkeypatch=monkeypatch) if t.name == "kg_search")
    return tool.input_schema
