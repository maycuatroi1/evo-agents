"""The turn of a chat run in its thread (``chats.service.turns``; plan hub-ideas-from-orca, criterion a3): what its
agent does now under the message it took, the hub's message that says it failed, was lost or was stopped naming the
run, the diffstat on the last message of a run that changed files, and none of it for a reader who may not read the run.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub import chats
from tests.hub import test_credentials_api as credentials_api
from tests.hub.test_chat_runs import (  # noqa: F401 (app_key, client and hub are fixtures)
    OPEN_SINKS,
    OTHER,
    PROJECT,
    app_key,
    chat_worker,
    client,
    created,
    ended,
    hub,
    message,
    moved,
    reply,
    started,
    thread,
)


def called(client, worker: dict, run_id: int, first: int, *calls: dict) -> None:
    """Tool calls (ACP's tool_call events) of the agent of run ``run_id``, numbered from ``first``."""
    at = datetime.now(UTC).isoformat()
    events = [{"seq": first + n, "at": at, "kind": "tool_call", "body": body} for n, body in enumerate(calls)]
    response = client.post(f"/v1/worker/runs/{run_id}/events", json={"events": events}, headers=worker["headers"])
    assert response.status_code == 200, response.text


def test_a_working_chat_runs_progress_says_what_its_agent_does_from_its_latest_tool_call(client, hub):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, worker, chat)
    (item,) = message(client, hub["owner"], chat["id"], mention["id"])["progress"]
    assert item["step"] == "working" and item["started_at"] is not None and item["activity"] is None
    read = {"toolCallId": "t1", "title": "Read", "kind": "read", "rawInput": {"file_path": "/src/evo-agents/a/b.py"}}
    test = {
        "toolCallId": "t2",
        "title": "Bash",
        "kind": "execute",
        "rawInput": {"command": "cd /src/evo-agents && uv run pytest -q tests/test_wait.py"},
    }
    called(client, worker, spec["id"], 1, read)
    (item,) = message(client, hub["owner"], chat["id"], mention["id"])["progress"]
    assert item["activity"] == {"intent": "explore", "object": "b.py"}
    called(client, worker, spec["id"], 2, test)
    (item,) = message(client, hub["owner"], chat["id"], mention["id"])["progress"]
    assert item["activity"] == {"intent": "test", "object": "pytest -q tests/test_wait.py"}


def test_a_failed_chat_runs_hub_message_carries_its_turn_for_who_may_read_the_run(client, hub):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"], people=[OTHER])
    mention, spec = started(client, hub, worker, chat)
    moved(client, worker, spec["id"], "failed", error="Rate limit\nretry after 60s", failure_cause="rate_limit")
    said = thread(client, hub["other"], chat["id"], mention["id"])[-1]
    assert said["author"]["kind"] == "hub" and said["body"].startswith(f"Run #{spec['id']} of @reviewer failed")
    turn = said["turn"]
    assert (turn["run_id"], turn["handle"], turn["state"], turn["error"]) == (
        spec["id"],
        "reviewer",
        "failed",
        "Rate limit",
    )
    assert turn["started_at"] is not None and turn["finished_at"] is not None
    assert thread(client, hub["other"], chat["id"], mention["id"])[0]["turn"] is None, "the person's message has none"

    # the hub's sink no longer carries the project's default label: the runs of no plan read as none on the hub
    closed = [{**sink, "clearance": {"level": "public", "location": "any"}} for sink in OPEN_SINKS]
    body = {**credentials_api.registration(credentials_api.DISPATCHED), "sinks": closed}
    assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=hub["admin"]).status_code == 200
    said = thread(client, hub["other"], chat["id"], mention["id"])[-1]
    assert said["turn"] is None and said["body"].startswith(f"Run #{spec['id']}"), "it reads as text"


def test_a_chat_run_stopped_once_its_worker_had_it_says_so_in_one_turn_line(client, hub):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, worker, chat)
    moved(client, worker, spec["id"], "cancelled")
    said = thread(client, hub["owner"], chat["id"], mention["id"])[-1]
    assert said["body"] == f"Run #{spec['id']} of @reviewer was stopped"
    assert (said["turn"]["run_id"], said["turn"]["state"]) == (spec["id"], "cancelled")


def test_a_done_chat_run_that_changed_files_puts_its_diffstat_on_its_last_message(client, hub):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, worker, chat)
    reply(client, worker, spec["id"], "Looking at the wait test.")
    before = reply(client, worker, spec["id"], "Replaced the sleep with a poll.")["seq"]
    ended(client, worker, spec["id"], diffstat={"files": 3, "insertions": 42, "deletions": 7})
    first, last = thread(client, hub["owner"], chat["id"], mention["id"])[-2:]
    assert first["turn"] is None, "the run's last message alone carries its turn"
    assert (last["turn"]["state"], last["turn"]["diffstat"]) == ("done", {"files": 3, "insertions": 42, "deletions": 7})
    after = client.get(f"/v1/chats/{chat['id']}/events", params={"after": before}, headers=hub["owner"]).json()
    changed = [e["message"]["id"] for e in after["events"] if e["kind"] == chats.MESSAGE_CHANGED]
    assert last["id"] in changed, "the thread learns the diffstat when the run ends"
