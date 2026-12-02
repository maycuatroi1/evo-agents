"""An agent of a chat run asks an agent of another project (``evo-agents worker agent ask``,
``evo_agents.hub.server.agents.service.asks``), as criterion b4 of the plan chat-first-home names it.

b4: the ask makes a run of the agent asked, on its pool, for the person at the origin of the chain, one hop further,
linked to the asking run by ``spawned_by_run_id``; the asking run parks on a wait and holds no worker, and the end of
the run asked wakes it with the answer, or with why it failed; the thread of the asking run shows what was asked and
the answer. The hub refuses, with why and with no run, when that person may not give the agent work, when the agent
has no pool, and never to the asking agent itself: hops have no limit.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import delete, func, insert, select, update

from evo_agents.hub import chat_runs
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import wait_cycles
from evo_agents.hub.tables import core as tables
from tests.hub.account_pool_setup import give_account_pool
from tests.hub.live import sql
from tests.hub.test_chat_runs import (  # noqa: F401
    CHECKOUTS,
    OTHER,
    OWNER,
    app_key,
    beat,
    chat_worker,
    claim,
    client,
    created,
    ended,
    hub,
    in_chats,
    moved,
    recover,
    reply,
    started,
    thread,
)
from tests.hub.test_chats import agent
from tests.hub.test_plans import registration
from tests.hub.test_runs import expire, set_run, steady

KB = "lumen-kb"
KB_AGENT = "kb-bot"
KB_CHECKOUTS = {**CHECKOUTS, f"{KB}/evo-agents": {"path": "/src/lumen-kb", "branch": "main"}}
QUESTION = "Which service of lumen-kb signs the export links, and where is its key read?"


def kb_project(client, hub, db, role: str | None = "writer", login: str = OTHER) -> None:
    """Project lumen-kb with the agent kb-bot, which has a pool and an account pool; the owner is its admin, and
    ``login`` holds ``role`` there (no grant for None)."""
    assert client.put(f"/v1/projects/{KB}", json=registration(), headers=hub["admin"]).status_code == 200
    admin = {"role": "admin", "max_level": "internal"}
    assert client.put(f"/v1/admin/projects/{KB}/grants/{OWNER}", json=admin, headers=hub["admin"]).status_code == 200
    if role is not None:
        grant = {"role": role, "max_level": "internal"}
        response = client.put(f"/v1/admin/projects/{KB}/grants/{login}", json=grant, headers=hub["admin"])
        assert response.status_code == 200, response.text
    agent(client, hub["owner"], KB_AGENT, project=KB)
    give_account_pool(db, KB, KB_AGENT, OWNER)


def kb_node(client, headers, db, name: str = "kb-node") -> dict:
    """A worker of ``headers``' member in the pool of kb-bot, serving lumen-kb."""
    worker = chat_worker(client, headers, name, checkouts=KB_CHECKOUTS, pool=KB_AGENT)
    (pid,) = sql(db, select(tables.projects.c.id).where(tables.projects.c.name == KB))[0]
    sql(db, insert(tables.worker_projects).values(worker_id=worker["id"], project_id=pid))
    return worker


def ask(client, worker: dict, run_id: int, handle: str = KB_AGENT, text: str = QUESTION) -> dict:
    response = in_chats(client, worker, run_id, "agent/asks", {"handle": handle, "body": text})
    assert response.status_code == 201, response.text
    return response.json()


def runs_of(db) -> list[tuple]:
    r = tables.runs
    query = select(r.c.id, r.c.state, r.c.hop, r.c.spawned_by_run_id, r.c.resume_of_run_id).order_by(r.c.id)
    return sql(db, query.where(r.c.kind == "chat"))


def bodies(client, headers, chat: dict, root: int) -> list[str]:
    return [item["body"] for item in thread(client, headers, chat["id"], root)]


def test_delegation_parks_and_wakes_parent(client, hub, hub_db):
    kb_project(client, hub, hub_db)
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, studio, chat)
    parent = spec["id"]

    asked = ask(client, studio, parent)
    assert asked["refusal"] is None and asked["run_id"] is not None and asked["decision_id"] is not None
    child = asked["run_id"]
    r, d = tables.runs, tables.decisions
    (row,) = sql(
        hub_db,
        select(r.c.hop, r.c.spawned_by_run_id, r.c.spawned_wait_id, r.c.project_id, r.c.state).where(r.c.id == child),
    )
    (kb_id,) = sql(hub_db, select(tables.projects.c.id).where(tables.projects.c.name == KB))[0]
    assert row == (2, parent, asked["decision_id"], kb_id, "queued")
    view = client.get(f"/v1/projects/{KB}/runs/{child}", headers=hub["owner"]).json()
    assert (view["dispatched_by"], view["profile"], view["spawned_by_run_id"]) == (OWNER, KB_AGENT, parent)
    wait = sql(hub_db, select(d.c.run_id, d.c.category, d.c.state).where(d.c.id == asked["decision_id"]))
    assert wait == [(parent, "wait", "open")]
    shown = bodies(client, hub["owner"], chat, mention["id"])
    assert f"@reviewer asked @{KB_AGENT} of project {KB} (run #{child}): {QUESTION}" in shown

    # the agent ends its turn: the run waits only for the wait, so the reaper parks it and it holds no worker
    moved(client, studio, parent, "waiting")
    recover(client)
    assert sql(hub_db, select(r.c.state, r.c.worker_id).where(r.c.id == parent)) == [("parked", studio["id"])]

    taken = claim(client, node)
    assert taken is not None and taken["id"] == child
    moved(client, node, child, "running", session_id="sess-kb")
    reply(client, node, child, "The export service signs them; it reads the key in kb/export/keys.py::load_key.")
    # the worker pushes at the end of the turn: the hub's line of the push is not the answer
    push = {"repo": "evo-agents", "branch": f"chat/{child}", "head": "1" * 40}
    assert in_chats(client, node, child, "chat/pulls", push).status_code == 201
    ended(client, node, child)

    assert sql(hub_db, select(d.c.state).where(d.c.id == asked["decision_id"])) == [("answered",)]
    (answer,) = sql(hub_db, select(d.c.answer_text).where(d.c.id == asked["decision_id"]))[0]
    assert f"run #{child} of @{KB_AGENT}, which you asked, answered" in answer and "load_key" in answer
    resumed = sql(hub_db, select(r.c.id, r.c.state, r.c.pinned_worker_id).where(r.c.resume_of_run_id == parent))
    assert [(state, pinned) for _, state, pinned in resumed] == [("queued", studio["id"])]
    shown = bodies(client, hub["owner"], chat, mention["id"])
    assert any(item.startswith(f"@{KB_AGENT} answered (run #{child}):") and "load_key" in item for item in shown)

    # a run asked that fails wakes its asker with why
    (new_id,) = [run_id for run_id, *_ in resumed]
    assert claim(client, studio)["id"] == new_id
    moved(client, studio, new_id, "running", session_id="sess-1")
    again = ask(client, studio, new_id, text="And who rotates that key?")
    assert again["refusal"] is None
    assert claim(client, node)["id"] == again["run_id"]
    moved(client, node, again["run_id"], "running", session_id="sess-kb-2")
    moved(client, node, again["run_id"], "failed", error="the export repo has no checkout here")
    (answer,) = sql(hub_db, select(d.c.answer_text).where(d.c.id == again["decision_id"]))[0]
    assert f"run #{again['run_id']} of @{KB_AGENT}, which you asked, ended failed" in answer
    assert "the export repo has no checkout here" in answer
    shown = bodies(client, hub["owner"], chat, mention["id"])
    assert any(item.startswith(f"@{KB_AGENT} gave no answer: run #{again['run_id']} ended failed") for item in shown)


def test_an_agent_naming_the_agent_it_asked_is_refused_nothing(client, hub, hub_db):
    """The asking run's own messages that name @kb-bot, before it parks and after the answer resumes it, point at the
    run asked rather than saying @kb-bot is not in the chat; an agent it did not ask is a name in its words, refused
    nothing either, so no note shows under it."""
    kb_project(client, hub, hub_db)
    agent(client, hub["owner"], "kb-docs", project=KB)
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, studio, chat)
    child = ask(client, studio, spec["id"])["run_id"]

    def mentions_of(text: str) -> list[tuple]:
        (item,) = [item for item in thread(client, hub["owner"], chat["id"], mention["id"]) if item["body"] == text]
        return [(m["name"], m["run_id"], m["refusal"]) for m in item["mentions"]]

    waiting = f"I asked @{KB_AGENT}; @kb-docs may know too."
    reply(client, studio, spec["id"], waiting)
    assert mentions_of(waiting) == [(KB_AGENT, child, None), ("kb-docs", None, None)]

    moved(client, studio, spec["id"], "waiting")
    recover(client)
    assert claim(client, node)["id"] == child
    moved(client, node, child, "running", session_id="sess-kb")
    reply(client, node, child, "The export service signs them.")
    ended(client, node, child)
    r = tables.runs
    ((resumed,),) = sql(hub_db, select(r.c.id).where(r.c.resume_of_run_id == spec["id"]))
    assert claim(client, studio)["id"] == resumed
    moved(client, studio, resumed, "running", session_id="sess-1")
    answered = f"@{KB_AGENT} says the export service signs them."
    reply(client, studio, resumed, answered)
    assert mentions_of(answered) == [(KB_AGENT, child, None)]
    assert len(runs_of(hub_db)) == 3  # naming it handed @kb-bot no new work


def asked_and_parked(client, hub, db) -> tuple:
    """@reviewer's run in a chat asks @kb-bot and parks on the wait; @kb-bot's run is running on its node, which says it
    re-attaches: (studio, node, parent, child, wait id)."""
    kb_project(client, hub, db)
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], db)
    assert runs.REATTACH in node["features"]
    _, spec = started(client, hub, studio, created(client, hub["owner"]))
    asked = ask(client, studio, spec["id"])
    moved(client, studio, spec["id"], "waiting")
    recover(client)
    assert claim(client, node)["id"] == asked["run_id"]
    moved(client, node, asked["run_id"], "running", session_id="sess-kb")
    return studio, node, spec["id"], asked["run_id"], asked["decision_id"]


def wait_of(db, wait_id: int) -> tuple:
    d = tables.decisions
    return sql(db, select(d.c.state, d.c.answer_text).where(d.c.id == wait_id))[0]


def edges(client) -> list[wait_cycles.Edge]:
    async def read(engine):
        async with engine.connect() as conn:
            return (await wait_cycles.graph(conn))[0]

    return client.portal.call(read, client.app.state.engine)


def awaited(client, wait_id: int) -> int:
    """The run wait ``wait_id`` waits on in the wait-cycle graph: the last run of the chain that goes on from the run
    asked, whose end answers it."""
    return next(edge.awaited for edge in edges(client) if edge.wait_id == wait_id)


def test_a_run_asked_that_is_lost_and_comes_back_answers_its_asker(client, hub, hub_db):
    """The incident of 2026-11-15: the reaper lost the run asked (its worker missed a lease extension), the same pass
    woke the asker's wait with 'ended lost ... It gave no answer', the worker came back for the run a minute later, and
    the run, gone on in a resumed run, answered with no wait left to carry it."""
    studio, node, parent, child, wait_id = asked_and_parked(client, hub, hub_db)
    r, i = tables.runs, tables.run_inbox

    expire(hub_db, child)
    assert recover(client)["lost"] == 1
    ((retry, carried),) = sql(hub_db, select(r.c.id, r.c.spawned_wait_id).where(r.c.parent_run_id == child))
    assert carried == wait_id, "the next attempt carries the wait"
    recover(client)  # the next pass, whose wake_waits would wake a wait the loss had answered
    assert wait_of(hub_db, wait_id) == ("open", None)
    assert sql(hub_db, select(r.c.state).where(r.c.id == parent)) == [("parked",)]

    control = beat(client, node, held=[child])["runs"][0]  # its worker comes back for it
    assert (control["held"], control["state"], control["cancel"]) == (True, "running", False)
    assert sql(hub_db, select(r.c.state).where(r.c.id == retry)) == [("cancelled",)]
    assert wait_of(hub_db, wait_id) == ("open", None)
    assert awaited(client, wait_id) == child, "the cancelled next attempt is no run the asker waits on"

    # it goes on in its session, as a resumed run, with a message its worker did not take, and that run answers
    (owner,) = sql(hub_db, select(tables.users.c.id).where(tables.users.c.login == OWNER))[0]
    sql(hub_db, insert(i).values(run_id=child, sent_by=owner, body="Also say where the key is rotated."))
    reply(client, node, child, "Looking at the export service.")
    ended(client, node, child)
    assert wait_of(hub_db, wait_id) == ("open", None)
    ((resumed,),) = sql(hub_db, select(r.c.id).where(r.c.resume_of_run_id == child))
    assert awaited(client, wait_id) == resumed
    assert claim(client, node)["id"] == resumed
    moved(client, node, resumed, "running", session_id="sess-kb")
    sql(hub_db, update(i).values(delivered_at=func.now()).where(i.c.run_id == resumed))  # its worker took the message
    reply(client, node, resumed, "The export service signs them; kb/export/keys.py::load_key reads and rotates it.")
    ended(client, node, resumed)

    state, answer = wait_of(hub_db, wait_id)
    assert state == "answered" and f"run #{resumed} of @{KB_AGENT}, which you asked, answered" in answer
    assert "load_key" in answer and "lost" not in answer
    woke = sql(hub_db, select(r.c.state).where(r.c.resume_of_run_id == parent))
    assert woke == [("queued",)], "the asker goes on in its session with the answer"


def test_a_run_asked_that_is_lost_for_good_answers_by_its_next_attempt(client, hub, hub_db):
    studio, node, parent, child, wait_id = asked_and_parked(client, hub, hub_db)
    r = tables.runs
    expire(hub_db, child)
    assert recover(client)["lost"] == 1
    ((retry,),) = sql(hub_db, select(r.c.id).where(r.c.parent_run_id == child))
    assert wait_of(hub_db, wait_id) == ("open", None)
    assert awaited(client, wait_id) == retry, "the wait's edge reaches the next attempt, whose end answers it"
    back = wait_cycles.Edge(0, retry, parent)  # the next attempt asks the asker back and parks
    assert wait_cycles.cycles([*edges(client), back]), "a wait on a lost run whose next attempt waits back is a cycle"

    set_run(hub_db, child, finished_at=func.now() - timedelta(seconds=runs.REATTACH_SECONDS + 1))
    assert beat(client, node, held=[child])["runs"][0]["cancel"] is True  # back too late: its agent is stopped
    steady(hub_db, node)
    assert claim(client, node)["id"] == retry
    moved(client, node, retry, "running", session_id="sess-kb-2")
    reply(client, node, retry, "The export service signs them.")
    ended(client, node, retry)
    state, answer = wait_of(hub_db, wait_id)
    assert state == "answered" and f"run #{retry} of @{KB_AGENT}, which you asked, answered" in answer
    assert sql(hub_db, select(r.c.state).where(r.c.resume_of_run_id == parent)) == [("queued",)]


@pytest.mark.parametrize(
    ("role", "said"),
    [
        (None, f"no agent @{KB_AGENT} that {OTHER} can see"),
        ("reader", f"@{KB_AGENT} works for the writers of project {KB}, and {OTHER} holds reader there"),
    ],
)
def test_delegation_refused_without_right_to_task_target(client, hub, hub_db, role, said):
    """The origin of the chain is someone-else, a writer of evo-agents who may not give kb-bot work; the owner, admin
    of both projects and owner of the pools, could, and does not count."""
    kb_project(client, hub, hub_db, role=role)
    theirs = chat_worker(client, hub["other"], "theirs")
    kb_node(client, hub["other"], hub_db)
    chat = created(client, hub["other"])
    mention, spec = started_by(client, hub["other"], theirs, chat)
    before = runs_of(hub_db)

    refused = ask(client, theirs, spec["id"])
    assert refused == {"run_id": None, "decision_id": None, "refusal": said}
    assert runs_of(hub_db) == before
    d = tables.decisions
    assert sql(hub_db, select(func.count()).select_from(d).where(d.c.run_id == spec["id"])) == [(0,)]
    assert f"@{KB_AGENT}: {said}" in bodies(client, hub["other"], chat, mention["id"])


def test_delegation_has_no_hop_limit(client, hub, hub_db):
    kb_project(client, hub, hub_db)
    studio = chat_worker(client, hub["owner"], "studio")
    kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, studio, chat)
    r = tables.runs
    deep = 10  # far past the 3 hops the hub once allowed
    sql(hub_db, update(r).values(hop=deep).where(r.c.id == spec["id"]))
    before = runs_of(hub_db)

    # an agent with no pool of its own is refused with why, whatever the hop
    agent(client, hub["owner"], "kb-poolless", project=KB)
    p = tables.worker_pools
    profile = select(tables.agent_profiles.c.id).where(tables.agent_profiles.c.handle == "kb-poolless")
    sql(hub_db, delete(p).where(p.c.agent_id == profile.scalar_subquery()))
    no_pool = ask(client, studio, spec["id"], handle="kb-poolless")
    assert no_pool["run_id"] is None
    assert no_pool["refusal"].startswith("@kb-poolless has no pool of its own")
    assert [run_id for run_id, *_ in runs_of(hub_db)] == [run_id for run_id, *_ in before]
    taken = ask(client, studio, spec["id"])
    assert taken["refusal"] is None
    (row,) = sql(hub_db, select(r.c.hop, r.c.spawned_by_run_id).where(r.c.id == taken["run_id"]))
    assert row == (deep + 1, spec["id"])
    shown = bodies(client, hub["owner"], chat, mention["id"])
    assert f"@kb-poolless: {no_pool['refusal']}" in shown


def started_by(client, headers, worker: dict, chat: dict) -> tuple:
    """``started`` for the member of ``headers``: their mention of @reviewer, its run claimed by ``worker``."""
    from tests.hub.test_chat_runs import sent

    mention = sent(client, headers, chat["id"], "@reviewer where do the export links come from?")
    spec = claim(client, worker)
    assert spec is not None and spec["kind"] == "chat", spec
    moved(client, worker, spec["id"], "running", session_id="sess-2")
    return mention, spec


@pytest.mark.parametrize(
    ("pull", "opened", "problem", "draft"),
    [(True, True, None, True), (True, True, None, False), (True, False, None, True), (False, False, None, True)],
)
def test_the_line_of_a_push_is_known(pull, opened, problem, draft):
    url = "https://github.com/lumen-org/evo-agents/pull/3" if pull else "https://github.com/lumen-org/evo-agents"
    said = chat_runs.pull_text("evo-agents", "chat/41", url, pull=pull, opened=opened, problem=problem, draft=draft)
    assert chat_runs.is_pull_text(said)
    for other in (None, "the GitHub App refused it"):
        text = chat_runs.pull_text("evo-agents", "chat/41", None, pull=False, opened=False, problem=other)
        assert chat_runs.is_pull_text(text)
    assert not chat_runs.is_pull_text("Pushed the fix to chat/41 of evo-agents: the export key is read once.")
    assert not chat_runs.is_pull_text(said + "\n\nThe answer: the export service signs them.")


LEFT = "the merge of chat/7 into main, which needs a maintainer of lumen-kb"


def test_ask_outcome_recorded(client, hub, hub_db):
    """a7: the agent asked records its outcome with what is left on the brief of its run, the asking run's answer
    opens with it, and a session no agent handed work is refused."""
    kb_project(client, hub, hub_db)
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    _, spec = started(client, hub, studio, chat)
    parent = spec["id"]
    refused = in_chats(client, studio, parent, "agent/answer", {"outcome": "met"})
    assert refused.status_code == 409, refused.text

    asked = ask(client, studio, parent)
    child = asked["run_id"]
    assert claim(client, node)["id"] == child
    moved(client, node, child, "running", session_id="sess-kb")
    blocked = in_chats(client, node, child, "agent/answer", {"outcome": "blocked"})
    assert blocked.status_code == 422, blocked.text
    answered = in_chats(client, node, child, "agent/answer", {"outcome": "not_met", "left": LEFT})
    assert answered.status_code == 200, answered.text
    assert answered.json() == {"run_id": child, "outcome": "not_met", "left": LEFT}
    b = tables.agent_ask_briefs
    stored = sql(hub_db, select(b.c.outcome, b.c.outcome_left, b.c.asked_by_run_id).where(b.c.run_id == child))
    assert stored == [("not_met", LEFT, parent)]
    reply(client, node, child, "The export service signs them; it reads the key in kb/export/keys.py::load_key.")
    ended(client, node, child)

    d = tables.decisions
    (answer,) = sql(hub_db, select(d.c.answer_text).where(d.c.id == asked["decision_id"]))[0]
    opening, reply_at = answer.index(f"Outcome: not_met; left: {LEFT}"), answer.index("load_key")
    assert opening < reply_at


def test_ask_outcome_left_withheld_across_labels(client, hub, hub_db):
    """a7: what is left passes the label check the answer passes: the asking run of a project that may not read the
    project asked learns the outcome, never what is left."""
    from tests.hub.test_cross_project_reads import ABOVE, kb_above

    kb_above(client, hub, hub_db, default="customer")
    studio = chat_worker(client, hub["owner"], "studio")
    node = kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"])
    _, spec = started(client, hub, studio, chat)
    asked = ask(client, studio, spec["id"])
    child = asked["run_id"]
    assert claim(client, node)["id"] == child
    moved(client, node, child, "running", session_id="sess-kb")
    left = "Northwind's signing key must be rotated by a person first"
    assert in_chats(client, node, child, "agent/answer", {"outcome": "not_met", "left": left}).status_code == 200
    reply(client, node, child, "Northwind's export key is read in kb/export/keys.py::load_key.")
    ended(client, node, child)

    d = tables.decisions
    (answer,) = sql(hub_db, select(d.c.answer_text).where(d.c.id == asked["decision_id"]))[0]
    assert f"run #{child} of @{KB_AGENT}, which you asked, ended done with outcome not_met" in answer
    assert ABOVE in answer and "Northwind" not in answer and "rotated" not in answer
