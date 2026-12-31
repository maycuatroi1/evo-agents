import json

import pytest

from evo_agents.cli import main
from evo_agents.hub.client import CONNECTIONS, Credentials
from evo_agents.hub.kg.client.remote import RemoteSession, open_session
from evo_agents.hub.mcp import proxy

RUN = 52


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def send(method, url, headers, data, timeout):
        sent.append(dict(headers))
        result = {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"project": "lumen-a", "ok": True}}
        return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()

    monkeypatch.setattr(CONNECTIONS, "send", send)
    monkeypatch.setattr(proxy, "run_credentials", lambda: Credentials("https://hub.lumenops.example", "o", "t", RUN))
    monkeypatch.setenv("EVO_RUN_ID", str(RUN))
    monkeypatch.setenv("EVO_RUN_PROJECT", "lumen-a")
    monkeypatch.delenv("EVO_KG_PROJECT", raising=False)
    return sent


def test_a_run_refuses_another_project_without_calling_the_hub(calls, capsys):
    code = main(["kg", "query", "--project", "lumen-b", "--json", "status"])

    assert code == 1
    out = capsys.readouterr()
    assert "lumen-a" in out.out + out.err and "lumen-b" in out.out + out.err
    assert calls == []


def test_a_run_session_opened_for_another_project_carries_the_error(calls):
    session = open_session("hub", "lumen-b", "agent", allow_projectless=True)

    result = session.call("kg_status", {})

    assert result["isError"] is True
    assert "lumen-a" in result["content"][0]["text"] and "lumen-b" in result["content"][0]["text"]
    assert calls == []


@pytest.mark.parametrize("project", ["lumen-a", None])
def test_a_run_keeps_its_own_project_or_none_passed(calls, project):
    session = open_session("hub", project, "agent")

    assert isinstance(session, RemoteSession)
    session.call("kg_status", {})
    assert len(calls) == 1


def test_without_the_run_project_variable_the_check_is_skipped(calls, monkeypatch):
    monkeypatch.delenv("EVO_RUN_PROJECT")

    assert isinstance(open_session("hub", "lumen-b", "agent"), RemoteSession)
