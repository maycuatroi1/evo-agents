import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import insert, select, update

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_overview import (
    OWNER,
    add_decision,
    client,  # noqa: F401 (a fixture)
    db_now,
    members,  # noqa: F401 (a fixture)
    overview,
    world,  # noqa: F401 (a fixture)
)
from tests.hub.test_today import proposed, today_of


def counted(client, headers) -> dict:
    response = client.get("/v1/me/notifications/count", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def attention(client, headers) -> int:
    response = client.get("/v1/me/notifications/attention", params={"since": "2999-01-01T00:00:00Z"}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["count"]


def proposal_in_inbox(db, run_id: int, login: str) -> int:
    proposal_id = proposed(db, "evo-agents", run_id)
    owner = select(tables.users.c.id).where(tables.users.c.login == login).scalar_subquery()
    project = select(tables.proposals.c.project_id).where(tables.proposals.c.id == proposal_id).scalar_subquery()
    told = {"user_id": owner, "kind": "proposal", "project_id": project, "proposal_id": proposal_id}
    sql(db, insert(tables.notifications).values(**told, title="Proposal", link=f"/inbox?proposal={proposal_id}"))
    return proposal_id


def make_wait(db, decision_id: int) -> None:
    decisions = tables.decisions
    sql(db, update(decisions).values(category="wait").where(decisions.c.id == decision_id))


def inbox_asks(client, headers) -> set[tuple[str, int]]:
    response = client.get("/v1/me/notifications", params={"limit": 100}, headers=headers)
    assert response.status_code == 200, response.text
    found = set()
    for item in response.json()["notifications"]:
        if item["kind"] == "decision" and item["decision_state"] == "open":
            found.add(("decision", item["decision_id"]))
        elif item["kind"] == "proposal" and item["proposal_state"] == "open":
            found.add(("proposal", item["proposal_id"]))
    return found


def every_number(client, headers) -> dict:
    count = counted(client, headers)
    return {
        "nav": count["needs_you"],
        "parts": count["open_decisions"] + count["open_proposals"] + count["open_items"],
        "tab": attention(client, headers),
        "today": today_of(client, headers)["needs_you_count"],
        "home": overview(client, headers)["counts"]["waiting_on_you"],
    }


def test_every_surface_counts_the_same_open_items(client, members, world, hub_db):
    headers = members[OWNER]
    proposal_id = proposal_in_inbox(hub_db, world["waiting"], OWNER)
    wait_id = add_decision(hub_db, world["waiting"], db_now(hub_db))
    make_wait(hub_db, wait_id)
    numbers = every_number(client, headers)
    assert set(numbers.values()) == {3}, numbers
    asks = {("decision", world["d_mine"]), ("decision", world["d_vault"]), ("proposal", proposal_id)}
    assert inbox_asks(client, headers) - {("decision", wait_id)} == asks
    shown = overview(client, headers)
    listed = [item["id"] for item in shown["open_decisions"] if item["asks_you"]]
    today = [item["id"] for item in today_of(client, headers)["needs_you"]]
    assert listed == today == [world["d_mine"], world["d_vault"]]


def test_marking_read_clears_the_badge_and_keeps_what_waits(client, members, world, hub_db):
    headers = members[OWNER]
    proposal_in_inbox(hub_db, world["waiting"], OWNER)
    assert (counted(client, headers)["needs_you_unread"], attention(client, headers)) == (3, 3)
    read = client.post("/v1/me/notifications/read", json={"all": True}, headers=headers)
    assert read.status_code == 200, read.text
    count = counted(client, headers)
    assert (count["needs_you"], count["needs_you_unread"], attention(client, headers)) == (3, 0, 0)
    assert today_of(client, headers)["needs_you_count"] == overview(client, headers)["counts"]["waiting_on_you"] == 3


def test_wait_decisions_are_never_questions(client, members, world, hub_db):
    headers = members[OWNER]
    make_wait(hub_db, world["d_mine"])
    count = counted(client, headers)
    assert (count["needs_you"], count["open_decisions"], count["waits"]) == (1, 1, 1)
    assert set(every_number(client, headers).values()) == {1}
    assert [item["id"] for item in today_of(client, headers)["needs_you"]] == [world["d_vault"]]
    wait = next(item for item in overview(client, headers)["open_decisions"] if item["id"] == world["d_mine"])
    assert (wait["category"], wait["yours"], wait["asks_you"]) == ("wait", True, False)
