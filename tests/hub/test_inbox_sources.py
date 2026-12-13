from __future__ import annotations

from datetime import UTC
from types import SimpleNamespace

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub import jobs
from evo_agents.hub.tables import core as tables
from evo_agents.hub.worker import queue
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_ba_agent import members  # noqa: F401 (a fixture)
from tests.hub.test_decisions_page import db_now, sent, user_id
from tests.hub.test_loop_admission import REPO, push_plan
from tests.hub.test_loop_tick import (  # noqa: F401 (client, hub and loop_core are fixtures)
    GOALS,
    METRIC,
    client,
    hub,
    loop_core,
    policy,
    project_id,
)
from tests.hub.test_runs import OTHER, OWNER, PROJECT
from tests.hub.test_strategist_agent import CHI, READER

app_key = credentials_api.app_key
COUNT = "/v1/me/notifications/count"
LISTED = "/v1/me/notifications"


def synced(client) -> dict:
    found = SimpleNamespace(engine=client.app.state.engine, config=client.app.state.config)
    context = SimpleNamespace(additional_context={"hub": found})
    return client.portal.call(queue.tasks[jobs.INBOX_ITEMS].func, context)


def items_of(db, login: str) -> dict[str, tuple]:
    n = tables.notifications
    key = n.c.details["item_key"].astext
    query = select(key, n.c.notice_kind, n.c.details["settled_at"].astext.is_not(None), n.c.title, n.c.link)
    query = query.where(n.c.user_id == user_id(db, login), key.is_not(None))
    return {row[0]: tuple(row[1:]) for row in sql(db, query)}


def kinds_open(db, login: str) -> list[str]:
    return sorted(key.split(":")[2] for key, (_, settled, *_) in items_of(db, login).items() if not settled)


def counted(client, headers) -> dict:
    found = client.get(COUNT, headers=headers)
    assert found.status_code == 200, found.text
    return found.json()


def test_every_decision_surface_reaches_the_inbox(client, hub, hub_db):
    policy(client, hub, {"enabled": True})
    pid, owner = project_id(hub_db), user_id(hub_db, OWNER)
    late = {"statement": "Corner shops reorder twice a week", "metric": METRIC, "deadline": "2026-01-31"}
    assert client.put(f"{GOALS}/G-2", json=late, headers=hub["owner"]).status_code == 200
    first = db_now(hub_db).astimezone(UTC).replace(day=1, hour=10, minute=0, second=0, microsecond=0)
    assert sent(client, first) == {"goal_review": 1}
    b = tables.builder_proposals
    change = {"kind": "policy", "change": {"set": {"loop.dispatches_per_hour": 3}}, "base_version": 1}
    change |= {"project_id": pid, "summary": "Hand out three runs an hour", "proposed_by": owner}
    ((builder_id,),) = sql(hub_db, insert(b).values(change).returning(b.c.id))
    push_plan(client, hub, "reorder-button", (REPO,))
    q = tables.merge_queue
    request = {"project_id": pid, "repo": REPO, "iid": 7, "source": "plan", "target_branch": "main"}
    request |= {"source_branch": "evo/reorder-button", "plan_id": "reorder-button", "state": "blocked"}
    request["reason"] = "gate 3 (score hacking): the diff shows signs of score hacking (ci_changed)"
    ((merge_id,),) = sql(hub_db, insert(q).values(request).returning(q.c.id))
    d, v = tables.srs.documents, tables.srs.versions
    ((document_id, version_id, label),) = sql(
        hub_db,
        select(d.c.id, v.c.id, d.c.label).join_from(v, d, d.c.id == v.c.document_id).where(d.c.slug == "demo-shop"),
    )
    f = tables.srs.findings
    finding = {"document_id": document_id, "version_id": version_id, "kind": "contradiction", "level": "decide"}
    finding |= {
        "sources": [{"kind": "version", "ref": "demo-shop@1"}],
        "summary": "Two rules disagree on the reorder day",
        "label": label,
    }
    ((finding_id,),) = sql(hub_db, insert(f).values(finding).returning(f.c.id))

    first_pass = synced(client)
    assert (first_pass["told"], first_pass["adopted"], first_pass["settled"]) == (6, 1, 0)
    assert kinds_open(hub_db, OWNER) == [
        "goal_overdue",
        "goal_review",
        "merge_held",
        "policy_proposal",
        "srs_finding",
    ]
    assert kinds_open(hub_db, OTHER) == kinds_open(hub_db, CHI) == ["srs_finding"]
    assert kinds_open(hub_db, READER) == [], "a reader decides nothing"
    mine = items_of(hub_db, OWNER)
    adopted = [entry for key, entry in mine.items() if ":goal_review:" in key]
    assert [entry[0] for entry in adopted] == ["goal_review"], "the notice that announced it became the item"
    held = mine[f"board:{pid}:merge_held:{merge_id}"]
    assert held[0] == "decide_item" and held[2].startswith(f"Merge request !7 of {REPO} blocked at gate 3")
    assert held[3] == f"/p/{PROJECT}/merge-queue"
    assert f"board:{pid}:policy_proposal:{builder_id}" in mine
    count = counted(client, hub["owner"])
    assert count["open_items"] == 5
    assert count["needs_you"] == count["open_decisions"] + count["open_proposals"] + count["open_items"]
    assert counted(client, hub["reader"])["open_items"] == 0
    listed = client.get(LISTED, params={"kind": "item", "project": PROJECT}, headers=hub["owner"])
    assert listed.status_code == 200, listed.text
    assert sorted(entry["item_state"] for entry in listed.json()["notifications"]) == ["open"] * 5

    again = synced(client)
    assert (again["told"], again["adopted"], again["settled"]) == (0, 0, 0)
    assert len(items_of(hub_db, OWNER)) == 5, "a second pass adds nothing"

    sql(hub_db, update(q).where(q.c.id == merge_id).values(state="merged"))
    sql(
        hub_db,
        update(f)
        .where(f.c.id == finding_id)
        .values(status="resolved", resolution="Monday wins", settled_at=func.now()),
    )
    assert synced(client)["settled"] == 4
    assert kinds_open(hub_db, OWNER) == ["goal_overdue", "goal_review", "policy_proposal"]
    assert kinds_open(hub_db, OTHER) == []
    assert counted(client, hub["owner"])["open_items"] == 3
    listed = client.get(LISTED, params={"kind": "item"}, headers=hub["other"]).json()["notifications"]
    assert [entry["item_state"] for entry in listed] == ["settled"]
