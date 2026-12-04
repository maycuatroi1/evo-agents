"""A build goes on to its deliver only with a plan that keeps every acceptance criterion of its use cases
(``evo_agents.hub.server.loop.acceptance_gate``), criterion a3 of plan delivered-means-verified: the author request
lists each criterion by id, and a plan that leaves one out of its acceptance, names one in its non-goals or asks a
blocking open question makes the build wait for the owner of its use cases (``acceptance_gap``), who has the plan
written again with their words or waives the criteria for this version with a reason. The pure part runs without
Postgres; the rest needs EVO_HUB_TEST_DSN. The sample is ``tests/hub/fixtures/srs/demo-shop-srs.md`` with an
Expectation row on UC ORD-1."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.loop import rules
from evo_agents.hub.server.loop.acceptance_gate import Wanted, gap_of
from evo_agents.hub.server.loop.model import Gap, RunView
from tests.hub import pg
from tests.hub.test_loop_rules import build, view

WANTED = [Wanted(f"UC ORD-1 ac{n}", "words", f"ac{n}", "d", 5, 41, 7) for n in (1, 2, 3)]


def test_a_plan_keeps_a_criterion_named_in_its_acceptance_and_outside_its_non_goals():
    body = {"acceptance": [{"id": "a1", "what": "UC ORD-1 ac1 and UC ORD-1 ac2"}], "non_goals": ["UC ORD-1 ac2"]}
    gap = gap_of("northwind-reorder", 3, body, WANTED)
    assert (gap.missing, gap.dropped, gap.blocking) == (("UC ORD-1 ac3",), ("UC ORD-1 ac2",), ())
    assert gap.criteria == ["UC ORD-1 ac2", "UC ORD-1 ac3"]
    assert gap_of("p", 1, {"acceptance": "UC ORD-1 ac12"}, WANTED[:1]).missing == ("UC ORD-1 ac1",), "a whole id"
    whole = {"acceptance": "UC ORD-1 ac1, UC ORD-1 ac2, UC ORD-1 ac3"}
    assert gap_of("p", 1, whole, WANTED) is None
    asking = whole | {
        "open_questions": [{"q": "Which carrier?", "blocking": True}, {"q": "Colour?", "blocking": False}]
    }
    assert gap_of("p", 1, asking, WANTED).blocking == ("Which carrier?",)
    assert gap_of("p", 1, asking, WANTED, answered=True) is None, "the owner waived this revision"


def test_a_build_whose_plan_has_a_gap_waits_for_a_person_instead_of_its_deliver():
    running = build("running", None, run_id=700)
    wrote = view(runs={700: RunView(700, "author", "done", "northwind-reorder")})
    assert rules.move_build(running, wrote).spawn, "no gap: a deliver of its plan"
    gap = Gap("northwind-reorder", 3, missing=("UC ORD-1 ac2",))
    waits = rules.move_build(running, replace(wrote, gaps={running.id: gap}))
    assert (waits.state, waits.reason, waits.spawn) == ("waiting_human", "acceptance_gap", ())
    figures = {"plan": "northwind-reorder", "criteria": ["UC ORD-1 ac2"], "questions": 0}
    assert waits.detail == {"acceptance": figures}
    waiting = replace(running, state="waiting_human", reason="acceptance_gap", detail={"acceptance": figures})
    assert rules.move_build(waiting, replace(wrote, gaps={running.id: gap})) is None, "it waits on"
    assert rules.move_build(waiting, wrote).spawn, "waived: it goes on to its deliver"
    rewrite = replace(running, state="queued", detail={"rewrite": {"words": "name ac2"}})
    assert rules.move_build(rewrite, wrote) is None, "written again: its author run, not a plan that covers it"


if pg.DSN:
    from sqlalchemy import func, select, update

    from evo_agents.hub.server.loop import texts
    from evo_agents.hub.server.loop.model import ItemView
    from evo_agents.hub.server.loop.tick import tick
    from evo_agents.hub.server.runs.service.dispatch import insert_run
    from evo_agents.hub.tables import core as tables
    from tests.hub.live import sql
    from tests.hub.test_ba_agent import (  # noqa: F401 (app_key, client, hub, members and srs_core are fixtures)
        PROJECT,
        SRS,
        client,
        hub,
        members,
        srs_core,
        submitted,
    )
    from tests.hub.test_ba_agent import review as whole
    from tests.hub.test_credentials_api import app_key  # noqa: F401
    from tests.hub.test_loop_srs_backlog import goal, ids, run
    from tests.hub.test_loop_tick import confirm, policy
    from tests.hub.test_runs import add_worker
    from tests.hub.test_srs_acceptance import with_expectation

    PLAN = "northwind-orders"
    CRITERIA = ("UC ORD-1 ac1", "UC ORD-1 ac2")

    def ticked(client, project: int) -> dict:
        return client.portal.call(partial(tick, client.app.state.engine, project, dispatch=None))

    def written(client, hub, **body) -> None:
        """Plan PLAN, which names every use case of the build: the plan its author run, ended with none of its own,
        would deliver."""
        step = {"id": 1, "title": "Orders", "repo": "evo-agents", "what": "Orders: UC ORD-1 and UC ORD-2."}
        given = {
            "id": PLAN,
            "goal": "Orders.",
            "repos": [{"repo": "evo-agents"}],
            "steps": [step | {"status": "pending"}],
        }
        answer = client.put(f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": given | body}, headers=hub["owner"])
        assert answer.status_code == 200, answer.text

    def ended_author_run(client, hub, hub_db, project: int) -> tuple[int, int]:
        """The build holding UC ORD-1, running with an author run that ended done: (build, run) ids."""
        i, r = tables.loop_items, tables.runs
        builds = sql(hub_db, select(i.c.id, i.c.detail).where(i.c.kind == "build"))
        orders = next(
            id_ for id_, detail in builds if "UC ORD-1" in [c["code"] for c in detail["backlog"]["use_cases"]]
        )
        values = {"kind": "author", "project_id": project, "title": "Loop build", "request": "Write the plan"}
        values |= {"dispatched_by": sql(hub_db, select(tables.users.c.id).order_by(tables.users.c.id).limit(1))[0][0]}
        values |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": "headless", "approval": "auto"}
        values |= {"timeout_s": 3900, "repos": [{"repo": "evo-agents-harness", "branch": None}]}

        async def made() -> int:
            async with client.app.state.engine.begin() as conn:
                return await insert_run(conn, values)

        run_id = client.portal.call(made)
        worker = add_worker(client, hub["owner"], "studio")["id"]
        ended = {"state": "done", "worker_id": worker, "leased_at": func.now(), "finished_at": func.now()}
        sql(hub_db, update(r).where(r.c.id == run_id).values(ended))
        sql(hub_db, update(i).where(i.c.id == orders).values(state="running", run_id=run_id))
        return orders, run_id

    def started(client, hub, hub_db) -> tuple[int, int, int]:
        """demo-shop approved with two criteria on UC ORD-1, goal G-1 on its confirmed backlog, the Loop on and its
        builds made: (project, build, author run) ids."""
        text = with_expectation("The order shows in My orders", "Stock is held")
        made = client.post(f"{SRS}/import", json={"markdown": text, "slug": "demo-shop"}, headers=hub["chi"])
        assert made.status_code == 200, made.text
        submitted(client, hub["chi"], 1)
        assert whole(client, hub["other"], 1).json()["state"] == "approved"
        assert goal(client, hub).status_code == 200
        project, document, goal_id = ids(hub_db)
        confirm(hub_db, document, goal_id)
        policy(client, hub, {"enabled": True})
        ticked(client, project)
        return project, *ended_author_run(client, hub, hub_db, project)

    def row(db, item_id: int) -> dict:
        i = tables.loop_items
        found = sql(db, select(i.c.state, i.c.reason, i.c.detail).where(i.c.id == item_id))[0]
        return dict(zip(("state", "reason", "detail"), found, strict=True))

    def decision(db) -> tuple:
        d, u = tables.decisions, tables.users
        query = select(d.c.id, d.c.category, d.c.options, u.c.login).join_from(d, u, u.c.id == d.c.asked_of)
        (found,) = sql(db, query)
        return found

    def answered(client, headers, decision_id: int, option: str, text: str | None):
        path = f"/v1/projects/{PROJECT}/decisions/{decision_id}/answer"
        return client.post(path, json={"option": option, "text": text}, headers=headers)

    def delivers(db) -> list[str]:
        i = tables.loop_items
        return [plan for (plan,) in sql(db, select(i.c.plan_id).where(i.c.kind == "deliver"))]


@pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
def test_plan_dropping_a_criterion_waits_for_the_owner(client, hub, hub_db):
    project, build_id, _ = started(client, hub, hub_db)
    i = tables.loop_items
    queued = sql(hub_db, select(i.c.key, i.c.goal_id, i.c.srs_document_id, i.c.detail).where(i.c.id == build_id))[0]
    item = ItemView(
        build_id, "build", queued[0], "queued", None, queued[1], srs_document_id=queued[2], detail=queued[3]
    )
    asked = run(client, texts.srs_request, project, PROJECT, item)
    assert all(ref in asked for ref in CRITERIA) and "acceptance" in asked, "the request names every criterion"

    # the plan names ac1 and puts ac2 in its non-goals: the build waits for the goal's owner, no deliver
    written(client, hub, acceptance=[{"id": "a1", "what": "UC ORD-1 ac1"}], non_goals=["UC ORD-1 ac2"])
    report = ticked(client, project)
    assert report["asked"] == 1 and delivers(hub_db) == []
    waits = row(hub_db, build_id)
    assert (waits["state"], waits["reason"]) == ("waiting_human", "acceptance_gap")
    assert waits["detail"]["acceptance"] == {"plan": PLAN, "criteria": ["UC ORD-1 ac2"], "questions": 0}
    decision_id, category, options, asked_of = decision(hub_db)
    assert (category, [o["key"] for o in options], asked_of) == ("loop", ["rewrite", "waive"], "owner")
    assert ticked(client, project).get("asked", 0) == 0, "asked once for this revision"
    listed = client.get(f"/v1/projects/{PROJECT}/loop/items", headers=hub["chi"]).json()["items"]
    assert {e["id"]: e["reason"] for e in listed}[build_id] == "acceptance_gap", "the route shows its reason"

    # a waiver needs a reason; with one, ac2 is waived for this version and the build goes on to its deliver
    assert answered(client, hub["owner"], decision_id, "waive", " ").status_code == 422
    done = answered(client, hub["owner"], decision_id, "waive", "no mail server before launch")
    assert done.status_code == 200, done.text
    r = tables.srs.acceptance_results
    waived = sql(hub_db, select(r.c.criterion, r.c.outcome, r.c.note))
    assert waived == [("ac2", "waived", "no mail server before launch")]
    ticked(client, project)
    assert row(hub_db, build_id)["state"] == "done" and delivers(hub_db) == [PLAN]


@pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
def test_blocking_open_question_waits_for_the_owner(client, hub, hub_db):
    project, build_id, _ = started(client, hub, hub_db)
    question = {"q": "Which carrier ships the order?", "blocking": True}
    written(client, hub, acceptance=[{"id": "a1", "what": ", ".join(CRITERIA)}], open_questions=[question])
    assert ticked(client, project)["asked"] == 1 and delivers(hub_db) == []
    waits = row(hub_db, build_id)
    assert (waits["state"], waits["reason"]) == ("waiting_human", "acceptance_gap")
    assert waits["detail"]["acceptance"] == {"plan": PLAN, "criteria": [], "questions": 1}
    decision_id, _, _, _ = decision(hub_db)
    d = tables.decisions
    assert "Which carrier ships the order?" in sql(hub_db, select(d.c.context).where(d.c.id == decision_id))[0][0]

    # written again: the build is queued for a new author run, whose request carries the owner's words
    done = answered(client, hub["owner"], decision_id, "rewrite", "Ship with the shop's own van")
    assert done.status_code == 200, done.text
    queued = row(hub_db, build_id)
    assert (queued["state"], queued["reason"], queued["detail"]["decision"]) == ("queued", None, None)
    assert queued["detail"]["rewrite"]["words"] == "Ship with the shop's own van"
    i = tables.loop_items
    key, goal_id, document = sql(hub_db, select(i.c.key, i.c.goal_id, i.c.srs_document_id).where(i.c.id == build_id))[0]
    item = ItemView(build_id, "build", key, "queued", None, goal_id, srs_document_id=document, detail=queued["detail"])
    assert "Ship with the shop's own van" in run(client, texts.srs_request, project, PROJECT, item)
    ticked(client, project)
    assert row(hub_db, build_id)["state"] == "queued" and delivers(hub_db) == [], "not the plan that asked"
