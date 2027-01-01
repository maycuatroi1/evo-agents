import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="needs the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.plugins.service import tools  # noqa: E402
from evo_agents.schema import SHOWN_KEYS, bad_arguments, errors, validate  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {"document": {"type": "string"}, "version": {"type": "integer"}},
    "required": ["document"],
    "additionalProperties": False,
}


def problems(value, schema):
    return errors(validate(value, schema))


def test_bad_arguments_names_the_accepted_and_the_required_keys_after_the_problems():
    text = bad_arguments("docs__read", SCHEMA, problems({"file_path": "x"}, SCHEMA), 5)
    assert text.startswith("bad arguments for docs__read: ")
    assert text.endswith(". accepted keys: document, version. required keys: document")


def test_bad_arguments_of_a_schema_without_properties_is_the_plain_message():
    schema = {"type": "object"}
    text = bad_arguments("t", schema, problems("x", schema), 5)
    assert text == "bad arguments for t: arguments: expected object, got str", text


def test_bad_arguments_bounds_the_keys_it_lists():
    keys = {f"k{i:03}": {"type": "string"} for i in range(SHOWN_KEYS + 7)}
    schema = {"type": "object", "properties": keys, "additionalProperties": False}
    text = bad_arguments("t", schema, problems({"zzz": "secret-value"}, schema), 5)
    assert "k019" in text and "k020" not in text and "and 7 more" in text
    assert "secret-value" not in text


def test_a_plugin_tool_with_a_missing_required_key_lists_the_required_key(monkeypatch):
    item = {"name": "read", "input_schema": SCHEMA}

    async def visible(state, user, project):
        return "member", [(SimpleNamespace(name="docs"), item)]

    monkeypatch.setattr(tools, "visible", visible)
    answer = asyncio.run(tools.answer(None, None, "northwind", "docs__read", {"version": 2}))
    text = answer["content"][0]["text"]
    assert answer["isError"] is True and text.startswith("error: bad arguments for docs__read: "), text
    assert text.endswith("accepted keys: document, version. required keys: document"), text


def test_a_hub_tool_with_a_guessed_key_names_the_keys_it_accepts(monkeypatch):
    from evo_agents.hub.server.mcp import core as mcp_core
    from evo_agents.hub.server.security import Principal

    async def allowed(*args, **kwargs):
        return None

    monkeypatch.setattr(mcp_core.hub_settings, "require_tool", allowed)
    server = object.__new__(mcp_core.HubMcp)
    server.hub = SimpleNamespace(state=SimpleNamespace(engine=None))
    server._hub_tools = {"plan_show": object()}
    user = Principal(1, "bot", False, 1, "token", "h", run_id=None, scope=None)
    caller = mcp_core.Caller(user, "northwind", "sink", SimpleNamespace())
    answer = asyncio.run(server._answer(caller, "plan_show", {"id": "rollout"}, 1))
    text = answer["content"][0]["text"]
    assert answer["isError"] is True and text.startswith("error: bad arguments for plan_show: "), text
    assert "accepted keys: " in text and "required keys: " in text, text
