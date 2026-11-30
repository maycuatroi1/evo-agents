"""a8: GET /v1/projects/{p}/runs/{id}/crew gives the run that asked a run, the runs it asked with the outcome of each,
its trace and the open Orchestrator threads about it; a run of a project the caller has no grant on shows without its
goal and what is left."""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from tests.hub.test_agent_delegation import (  # noqa: F401  # noqa: F401
    KB,
    KB_AGENT,
    LEFT,
    QUESTION,
    app_key,
    chat_worker,
    claim,
    client,
    created,
    ended,
    hub,
    in_chats,
    kb_node,
    kb_project,
    moved,
    reply,
    started,
)
from tests.hub.test_chat_runs import PROJECT

GOAL = "name the service that signs the export links"


def crew(client, headers, project: str, run_id: int) -> dict:
    response = client.get(f"/v1/projects/{project}/runs/{run_id}/crew", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def asked_run(client, hub, hub_db, role="writer"):
    """(parent run, child run): a chat run of the studio agent asks kb-bot, which answers not_met."""
    kb_project(client, hub, hub_db, role=role)
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    _, spec = started(client, hub, studio, chat)
    parent = spec["id"]
    made = in_chats(client, studio, parent, "agent/asks", {"handle": KB_AGENT, "body": QUESTION, "goal": GOAL})
    assert made.status_code == 201, made.text
    child = made.json()["run_id"]
    assert claim(client, node)["id"] == child
    moved(client, node, child, "running", session_id="sess-kb")
    assert in_chats(client, node, child, "agent/answer", {"outcome": "not_met", "left": LEFT}).status_code == 200
    reply(client, node, child, "The export service signs them.")
    ended(client, node, child)
    return parent, child


def test_crew_lists_asked_and_asked_by(client, hub, hub_db):
    parent, child = asked_run(client, hub, hub_db)
    top = crew(client, hub["owner"], PROJECT, parent)
    assert top["asked_by"] is None and top["trace"] is None and top["orchestrator_threads"] == []
    (made,) = top["asked"]
    assert (made["run_id"], made["agent"], made["goal"], made["state"]) == (child, KB_AGENT, GOAL, "done")
    assert (made["outcome"], made["left"], made["project"], made["content_withheld"]) == ("not_met", LEFT, KB, False)

    down = crew(client, hub["owner"], KB, child)
    assert down["asked"] == []
    assert (down["asked_by"]["run_id"], down["asked_by"]["project"]) == (parent, PROJECT)


def test_crew_withholds_other_project_content(client, hub, hub_db):
    parent, child = asked_run(client, hub, hub_db, role=None)
    shown = crew(client, hub["other"], PROJECT, parent)
    (made,) = shown["asked"]
    assert (made["run_id"], made["agent"], made["state"], made["outcome"]) == (child, KB_AGENT, "done", "not_met")
    assert made["content_withheld"] is True
    assert made["goal"] is None and made["left"] is None
