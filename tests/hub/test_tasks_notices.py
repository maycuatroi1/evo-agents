"""The notice ``tasks_assigned`` of the hub feature tasks (``evo_agents.hub.server.tasks.service.notices``): a member
someone else puts in a slot of a task (assignee, BA, QA or Dev) finds it in their Inbox, sent through the core plugin
API with the kind the manifest declares; the member who made the write is not told; a member who stays in a slot is
not told again; the title is left out for a member whose grant does not reach the task's label; an import tells each
member once.
"""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.server.tasks import ASSIGNED, MANIFEST
from tests.hub.test_runs import PROJECT
from tests.hub.test_tasks_plugin import (  # noqa: F401 (fixtures)
    BASE,
    client,
    created,
    edited,
    hub,
    imported,
    members,
    sample_tasks,
    tasks_core,
)


def assigned(client, headers) -> list[dict]:
    """The member's notices of kind ``tasks_assigned``, oldest first."""
    answer = client.get("/v1/me/notifications", params={"kind": "notice"}, headers=headers)
    assert answer.status_code == 200, answer.text
    found = [n for n in answer.json()["notifications"] if n["notice_kind"] == ASSIGNED]
    return sorted(found, key=lambda n: n["id"])


def test_the_manifest_declares_the_notice_kind():
    [kind] = MANIFEST["contributes"]["notice_kinds"]
    assert kind["name"] == ASSIGNED and kind["title"] and kind["description"]
    assert kind["default_tier"] == "now"  # it asks for an act


def test_a_member_put_in_a_slot_is_told_once_and_the_writer_never(client, hub):
    task = created(client, hub["alice"], title="Pay by card", assignees=["alice", "bao"], roles={"qa": ["eve"]})
    ref = task["ref"]

    [told] = assigned(client, hub["bao"])
    assert told["title"] == f"{ref} assigned to you"
    assert told["body"] == f"alice assigned you {ref}: Pay by card"
    assert told["link"] == f"/p/{PROJECT}/x/tasks/board/{ref}"
    assert told["read_at"] is None  # it asks for an act: unread until the member opens it
    assert told["details"] == {
        "task": ref,
        "number": task["number"],
        "slots": ["assignee"],
        "by": "alice",
        "group": ref,
    }
    [qa] = assigned(client, hub["eve"])
    assert qa["title"] == f"{ref} assigned to you as QA" and qa["details"]["slots"] == ["qa"]
    assert assigned(client, hub["alice"]) == []  # nobody is told of their own act

    edited(client, hub["alice"], ref, assignees=["alice", "bao"], title="Pay by card, saved")
    assert len(assigned(client, hub["bao"])) == 1  # still in the slot: not told again

    edited(client, hub["bao"], ref, roles={"dev": ["owner", "bao"]})
    [dev] = assigned(client, hub["owner"])
    assert dev["title"] == f"{ref} assigned to you as Dev" and dev["body"].startswith("bao assigned you")
    assert len(assigned(client, hub["bao"])) == 1  # bao put themselves there

    edited(client, hub["owner"], ref, assignees=["alice"])
    edited(client, hub["owner"], ref, assignees=["alice", "bao"])
    again = assigned(client, hub["bao"])
    assert len(again) == 2 and again[-1]["body"] == f"owner assigned you {ref}: Pay by card, saved"


def test_a_member_whose_grant_does_not_reach_the_label_gets_the_ref_alone(client, hub):
    task = created(client, hub["alice"], title="Rotate the signing key", assignees=["outsider"])
    [told] = assigned(client, hub["outsider"])
    assert told["body"] == f"alice assigned you {task['ref']}."
    assert "Rotate" not in told["title"] and "title" not in told["details"]


def test_an_import_tells_each_member_once(client, hub):
    data = sample_tasks()
    data["tasks"][2]["assignees"] = ["p2"]  # bao: QA of the first task, assignee of the third
    done = imported(client, hub["alice"], data)
    assert done["created"] == ["T-1", "T-2", "T-3"]

    [told] = assigned(client, hub["bao"])
    assert told["title"] == "2 tasks assigned to you"
    assert told["body"] == "alice imported tasks that name you: T-1, T-3."
    assert told["link"] == f"/p/{PROJECT}/x/tasks/mine"
    assert told["details"] == {"tasks": ["T-1", "T-3"], "count": 2, "by": "alice", "import": True}
    assert assigned(client, hub["alice"]) == []  # alice imported it


def test_a_task_without_people_tells_nobody(client, hub):
    created(client, hub["alice"], title="Nobody's yet")
    for login in ("owner", "alice", "bao", "eve", "outsider"):
        assert assigned(client, hub[login]) == []
    assert BASE.endswith(PROJECT)
