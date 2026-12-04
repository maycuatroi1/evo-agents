"""Decisions that ask what an open one asks already (step 2 of plan decisions-without-owner-waits, a3): no two open
decisions of a project ask a person the same thing. Five runs that each ask for NODE_AUTH_TOKEN give one decision,
whose person is told once; the four later ones are merged into it, and when it is answered, each takes the same answer
in its run's inbox, a parked run resumed with it. A question of another variable, or of another category, asks
its person itself."""

import secrets

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.northwind_channel import northwind  # noqa: F401 (a fixture)
from tests.hub.test_author_decisions import (
    another,
    asks,
    client,  # noqa: F401 (a fixture)
    hub,  # noqa: F401 (a fixture)
)
from tests.hub.test_author_runs import CHECKOUTS, KINDS, publish_skill
from tests.hub.test_decision_autopilot import audits
from tests.hub.test_decisions import NOTHING_RECOVERED, answer, answered, decision, inbox, park
from tests.hub.test_runs import OWNER, PROJECT, add_worker, moved, recover, state_of

TOKEN = "NODE_AUTH_TOKEN"


def needs(client, worker: dict, run_id: int, env_var: str = TOKEN) -> dict:  # noqa: F811
    """The agent of ``run_id`` asks its owner for ``env_var``, a credential request."""
    request = {"env_var": env_var}
    return asks(
        client,
        worker,
        run_id,
        category="credential",
        question=f"npm publish of lumen-web needs {env_var}.",
        options=[],
        recommended=None,
        credential_request=request,
    )


def decision_notifications(db, login: str) -> list[int]:
    """The decisions ``login`` was told of, one per notification of kind decision."""
    n, u = tables.notifications, tables.users
    query = (
        select(n.c.decision_id)
        .join_from(n, u, u.c.id == n.c.user_id)
        .where(u.c.login == login, n.c.kind == "decision")
        .order_by(n.c.id)
    )
    return [row[0] for row in sql(db, query)]


def open_asks(db) -> list[tuple]:
    """(id, merged_into) of each open decision, oldest first."""
    d = tables.decisions
    return sql(db, select(d.c.id, d.c.merged_into).where(d.c.state == "open").order_by(d.c.id))


def five(client, hub, tmp_path) -> tuple[dict, list[int], list[dict]]:  # noqa: F811
    """Five author runs of the owner's on one worker that each asked for TOKEN and wait: (worker, run ids,
    decisions)."""
    publish_skill(client, hub, tmp_path, "The author mode: ask in the chat.")
    worker = add_worker(client, hub["owner"], "mac-mini", slots=5, checkouts=CHECKOUTS, pool=PROJECT)
    body = {"runtimes": worker["runtimes"], "checkouts": CHECKOUTS, "free_slots": 5, "runs": [], "run_kinds": KINDS}
    assert client.post("/v1/worker/heartbeat", json=body, headers=worker["headers"]).status_code == 200
    run_ids, asked = [], []
    for _ in range(5):
        run_id = another(client, hub, worker)
        asked.append(needs(client, worker, run_id))
        moved(client, worker, run_id, "waiting")
        run_ids.append(run_id)
    return worker, run_ids, asked


def test_parallel_credential_requests_share_one_decision(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, run_ids, asked = five(client, hub, tmp_path)
    primary = asked[0]["id"]
    assert asked[0]["merged_into"] is None
    assert [item["merged_into"] for item in asked[1:]] == [primary] * 4
    assert [item["run_id"] for item in asked] == run_ids, "each run waits on a decision of its own"
    # the person asked is told once, of the first; the others ask nobody
    assert decision_notifications(hub_db, OWNER) == [primary]
    unmerged = [row[0] for row in open_asks(hub_db) if row[1] is None]
    assert unmerged == [primary], "one open decision asks a person"

    # a merged decision is answered through the first one alone
    refused = answer(client, hub["owner"], asked[1]["id"], option="refuse")
    assert refused.status_code == 409, refused.text
    assert f"answer decision {primary}" in refused.json()["message"]

    # another variable, and a question of another category, ask the person themselves
    other = needs(client, worker, run_ids[0], env_var="NPM_REGISTRY_TOKEN")
    scope = asks(
        client, worker, run_ids[1], category="scope", question="Does lumen-web publish to npm on each tag too?"
    )
    assert other["merged_into"] is None and scope["merged_into"] is None
    assert decision_notifications(hub_db, OWNER) == [primary, other["id"], scope["id"]]


def test_answer_reaches_every_waiting_run(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, run_ids, asked = five(client, hub, tmp_path)
    primary, twins = asked[0]["id"], [item["id"] for item in asked[1:]]
    parked = run_ids[-1]
    park(hub_db, parked)
    assert recover(client) == {**NOTHING_RECOVERED, "parked": 1}
    assert state_of(hub_db, parked) == "parked"

    value = "npm_" + secrets.token_hex(18)
    found = answered(client, hub["owner"], primary, secret=value)
    assert (found["state"], found["answer_option"], found["answered_by"]) == ("answered", "value", OWNER)

    for run_id, twin in zip(run_ids[1:], twins, strict=True):
        took = decision(client, hub["owner"], twin)
        assert (took["state"], took["answer_option"], took["answered_by"]) == ("answered", "value", OWNER), twin
        assert took["merged_into"] == primary
        assert f"Decision #{primary} asked the same" in took["answer_text"]
        assert value not in took["answer_text"]
        if run_id == parked:
            # the parked run resumes on the worker with the answer in the inbox of the run that resumes it
            resumed = took["answer_run_id"]
            assert resumed != parked and state_of(hub_db, parked) == "done"
            assert state_of(hub_db, resumed) == "queued"
        else:
            assert took["answer_run_id"] == run_id, "the run waits: the answer goes to its own inbox"
            (message,) = inbox(client, worker, run_id)
            assert message["decision_id"] == twin and message["text"].startswith(f"Answer to decision #{twin}")
    (message,) = inbox(client, worker, run_ids[0])
    assert message["decision_id"] == primary
    assert open_asks(hub_db) == []
    answers = audits(hub_db, "decision.answer")
    assert len(answers) == 5
    assert sum(f"twin_of=decision:{primary}" in target for target in answers) == 4
    assert all(value not in target for target in answers)
    assert recover(client) == NOTHING_RECOVERED, "the reaper has nothing left to hand on"
    assert PROJECT in answers[0]
