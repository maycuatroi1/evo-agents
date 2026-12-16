from __future__ import annotations

import json
from functools import partial

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub import hub_events
from evo_agents.hub.server.loop import texts
from evo_agents.hub.server.loop.model import ItemView
from evo_agents.hub.server.loop.tick import tick
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_author_plans import put
from tests.hub.test_author_runs import HARNESS, author_worker, publish_skill
from tests.hub.test_ba_agent import (  # noqa: F401 (members is a fixture)
    OTHER,
    agent_of,
    delivered,
    enable_ba,
    members,
    review,
    running,
    submitted,
    tool,
    version,
    with_accounts,
)
from tests.hub.test_ba_agent import item as srs_item
from tests.hub.test_chat_runs import chat_worker
from tests.hub.test_inbox_sources import items_of, synced
from tests.hub.test_loop_admission import enable_strategist, waits
from tests.hub.test_loop_tick import (  # noqa: F401 (client, hub and loop_core are fixtures)
    FRAME,
    POLICY,
    SHORTAGE,
    answers_shortage,
    client,
    harness_listed,
    hub,
    item,
    items,
    ledger,
    loop_core,
    policy,
    project_id,
    push_baseline,
)
from tests.hub.test_plugin_runtimes import set_plugins
from tests.hub.test_runs import PROJECT, add_worker, audit_rows, claim, moved
from tests.hub.test_strategist_agent import CARD, OWNER, SLUG, edit
from tests.hub.test_value_check import NUMBER_KEY

app_key = credentials_api.app_key
TASKS = f"/v1/x/tasks/{PROJECT}"
PLAN = "pantry-reorder"
NEW_CASE = "UC ORD-4"
POOL = f"pool=agent-{PROJECT}"


def ticked(client, db) -> dict:
    return client.portal.call(partial(tick, client.app.state.engine, project_id(db)))


def run_of(db, run_id: int) -> dict:
    r, u, t = tables.runs, tables.users, tables.project_agent_types
    query = (
        select(r, u.c.login.label("owner"), t.c.name.label("agent_type"))
        .join_from(r, u, u.c.id == r.c.dispatched_by)
        .outerjoin(t, t.c.id == r.c.agent_type_id)
        .where(r.c.id == run_id)
    )
    (row,) = sql(db, query)
    return dict(zip([*r.columns.keys(), "owner", "agent_type"], row, strict=True))


def first_event(db, run_id: int) -> str:
    e = tables.run_events
    query = select(e.c.body["text"].astext).where(e.c.run_id == run_id).order_by(e.c.seq).limit(1)
    return sql(db, query)[0][0]


def tasks(db) -> list[tuple]:
    t = tables.tasks.items
    return sql(db, select(t.c.number, t.c.external_key, t.c.parent_id).order_by(t.c.number))


def done(db, run_id: int, worker: dict, state: str = "done") -> None:
    r = tables.runs
    ended = {"worker_id": worker["id"], "runtime": "claude-code", "leased_at": func.now(), "finished_at": func.now()}
    sql(db, update(r).where(r.c.id == run_id).values(state=state, **ended))


def plan_body() -> dict:
    return {
        "id": PLAN,
        "title": "Reorder from the order page",
        "goal": "Corner shops reorder in one tap.",
        "repos": [{"repo": "evo-agents", "branch": "loop/pantry-reorder"}],
        "steps": [
            {"id": 1, "title": "Reorder button", "repo": "evo-agents", "what": "the button", "status": "pending"},
        ],
    }


def said(client, worker: dict, run_id: int, text: str) -> None:
    response = client.post(f"/v1/worker/runs/{run_id}/chat", json={"text": text}, headers=worker["headers"])
    assert response.status_code == 201, response.text


def author_notices(db) -> int:
    n = tables.notifications
    return sql(db, select(func.count()).where(n.c.notice_kind == "author_waiting"))[0][0]


def frame_ready(client, hub, db, tmp_path) -> tuple[dict, int, int]:
    publish_skill(client, hub, tmp_path, "The author mode.")
    studio = author_worker(client, hub["owner"], "studio")
    with_accounts(client, PROJECT, OWNER)
    policy(client, hub, {"enabled": True})
    edit(client, hub["chi"], {"claim": "CL-1", "base_rev": 2, "status": "testing", "test_card": CARD})
    push_baseline(client, hub, "CL-1")
    ticked(client, db)
    submitted(client, hub["chi"], 1)
    assert review(client, hub["other"], 1).json()["state"] == "approved"
    ticked(client, db)
    delivered(client)
    t = tables.tasks.items
    ((frame_id, frame),) = sql(db, select(t.c.id, t.c.number).where(t.c.external_key == FRAME))
    child = client.post(
        f"{TASKS}/tasks", json={"title": "Reorder button on the order page", "parent": f"T-{frame}"}, headers=hub["chi"]
    )
    assert child.status_code == 201, child.text
    return studio, frame_id, frame


def test_loop_dispatch_hands_a_brainstorm_to_strategist_and_a_use_case_to_ba_whose_version_the_goal_owner_writes(
    client, hub, hub_db
):
    submitted(client, hub["chi"], 1)
    assert review(client, hub["other"], 1).json()["state"] == "approved"
    delivered(client)
    assert len(tasks(hub_db)) == 3
    enable_strategist(client, hub)
    enable_ba(client, hub, run_as=OTHER)
    studio = add_worker(client, hub["owner"], "studio")
    policy(client, hub, {"enabled": True})

    assert ticked(client, hub_db)["dispatched"] == 1
    brainstorm = item(hub_db, "brainstorm:G-1:r1")
    run = run_of(hub_db, brainstorm["run_id"])
    assert (run["kind"], run["agent_type"], run["owner"], brainstorm["state"]) == (
        "task",
        "strategist",
        OWNER,
        "running",
    )
    for said_ in ("goal G-1", "Corner shops reorder every week", NUMBER_KEY, f"the Lean Canvas {SLUG}"):
        assert said_ in run["request"], run["request"]
    assert (
        first_event(hub_db, run["id"])
        == f"Queued by the Loop of project {PROJECT} for work item #{brainstorm['id']} (brainstorm:G-1:r1)."
    )
    done(hub_db, run["id"], studio)
    ticked(client, hub_db)
    brainstorm = item(hub_db, "brainstorm:G-1:r1")
    assert (brainstorm["state"], brainstorm["detail"]["proposals"]) == ("done", 0)

    edit(client, hub["chi"], {"claim": "CL-1", "base_rev": 2, "status": "testing", "test_card": CARD})
    push_baseline(client, hub, "CL-1")
    assert ticked(client, hub_db)["dispatched"] == 1
    case = item(hub_db, f"use_case:{SLUG}:CL-1:b1")
    run = run_of(hub_db, case["run_id"])
    assert (run["kind"], run["agent_type"], run["owner"], case["owner"]) == ("task", "ba", OTHER, "@ba")
    assert (
        f"claim CL-1 of canvas {SLUG}" in run["request"] and f"written as {OWNER}, the goal's owner" in run["request"]
    )
    assert "Corner shops reorder weekly" in run["request"], "the claim's test card"

    lumen = chat_worker(client, hub["other"], "lumen-box", slots=3, pool="ba")
    assert set_plugins(client, hub["other"], lumen, ["srs"]).status_code == 200
    spec = running(client, lumen, "task")
    assert spec["id"] == case["run_id"]
    order = srs_item(client, hub["chi"], "UC ORD-1")
    body = "| Item | Content |\n|---|---|\n| Actor | Shop owner |\n| Trigger | The shop owner presses Reorder |"
    new = {"kind": "use_case", "code": NEW_CASE, "title": "Reorder", "parent": order["parent"], "body": body}
    text, error = tool(
        client, agent_of(lumen, spec["id"]), "srs__propose", document="demo-shop", base_version=1,
        summary="Reorder for CL-1", changes=[{"new": new}],
    )  # fmt: skip
    assert not error, text
    assert f"drafted by run #{spec['id']} and written as {OWNER}, who therefore does not approve it" in text, text
    proposed = version(client, hub["reader"], 2)
    assert (proposed["state"], proposed["author"], proposed["drafted_by_run"]) == ("in_review", OWNER, spec["id"])
    moved(client, lumen, spec["id"], "verifying", "done", summary="Version 2 in review.")

    ticked(client, hub_db)
    case = item(hub_db, f"use_case:{SLUG}:CL-1:b1")
    assert (case["state"], case["reason"], case["failures"]) == ("waiting_human", "srs_review", 0)
    assert case["detail"]["srs"] == {"document": "demo-shop", "version": 2}

    review_run = running(client, lumen, "task")
    assert "\nReview version 2 of" in review_run["prompt"], review_run["prompt"]
    text, error = tool(
        client, agent_of(lumen, review_run["id"]), "srs__propose", document="demo-shop", base_version=2,
        summary="x", changes=[{"key": order["key"], "title": "Place an order now"}],
    )  # fmt: skip
    assert error and "or of a task run of @ba the Loop of project" in text, text
    text, error = tool(
        client, agent_of(lumen, review_run["id"]), "srs__finding", action="record", document="demo-shop",
        kind="overlap", level="decide", summary="Reorder overlaps ordering", sources=[{"kind": "code", "ref": "UC ORD-1"}],
    )  # fmt: skip
    assert not error, text
    moved(client, lumen, review_run["id"], "verifying", "done", summary="One conflict.")
    ticked(client, hub_db)
    assert item(hub_db, f"use_case:{SLUG}:CL-1:b1")["reason"] == "srs_finding"
    configured = client.post(
        f"/v1/projects/{PROJECT}/plugins/srs/config", json={"values": {"wait_for_ba": False}}, headers=hub["owner"]
    )
    assert configured.status_code == 200, configured.text
    ticked(client, hub_db)
    case = item(hub_db, f"use_case:{SLUG}:CL-1:b1")
    assert (case["state"], case["reason"]) == ("waiting_human", "srs_review"), "a finding holds nothing then"

    assert review(client, hub["owner"], 2).status_code == 403, "the goal's owner wrote it"
    assert review(client, hub["chi"], 2).json()["state"] == "approved"
    ticked(client, hub_db)
    case = item(hub_db, f"use_case:{SLUG}:CL-1:b1")
    assert case["state"] == "done"
    build = item(hub_db, "build:srs:demo-shop:2:UC ORD-4")
    assert (build["state"], build["reason"], build["parent_id"]) == ("watching", "auto_tasks", case["id"])
    delivered(client)
    ticked(client, hub_db)
    assert [row[1] for row in tasks(hub_db)][3:] == ["srs:demo-shop:2:UC ORD-4"], "one frame task, auto_tasks's"
    build = item(hub_db, "build:srs:demo-shop:2:UC ORD-4")
    assert (build["state"], build["reason"]) == ("watching", "split"), "@ba splits the frame task first"

    chain = (len(tasks(hub_db)), len(items(hub_db)), len(ledger(hub_db)))
    s, e = tables.loop_states, tables.hub_events
    sql(hub_db, update(s).values(cursor=s.c.cursor - 3))
    ((payload,),) = sql(
        hub_db, select(e.c.payload).where(e.c.kind == hub_events.SRS_APPROVED).order_by(e.c.id.desc()).limit(1)
    )

    async def told_again():
        async with client.app.state.engine.begin() as conn:
            await hub_events.record(conn, hub_events.SRS_APPROVED, project_id(hub_db), payload)

    client.portal.call(told_again)
    delivered(client)
    ticked(client, hub_db)
    assert (len(tasks(hub_db)), len(items(hub_db)), len(ledger(hub_db))) == chain
    d = tables.decisions
    assert sql(hub_db, select(func.count()).where(d.c.category == "loop"))[0][0] == 0


def test_loop_dispatch_a_frame_task_gets_one_author_run_in_loop_mode_then_a_plan_run_of_its_plan(
    client, hub, hub_db, tmp_path
):
    harness_listed(client, hub)
    studio, frame_id, frame = frame_ready(client, hub, hub_db, tmp_path)

    assert ticked(client, hub_db)["dispatched"] == 1
    build = item(hub_db, f"build:{FRAME}")
    assert (build["state"], build["owner"], build["attempts"], build["task_id"]) == ("running", OWNER, 1, frame_id)
    run = run_of(hub_db, build["run_id"])
    assert (run["kind"], run["owner"], run["pinned_worker_id"], run["selector"], run["dispatched_via"]) == (
        "author",
        OWNER,
        None,
        [POOL],
        "machine",
    )
    assert (run["budget"], run["timeout_s"]) == ({"max_usd": None, "max_turns": 200, "max_seconds": 3600}, 3900)
    assert [entry["repo"] for entry in run["repos"]] == ["evo-agents-harness", "evo-agents"]
    for said_ in (f"frame task #{frame}", "UC ORD-1", "Place an order", "Child tasks, each a step:", "Reorder button"):
        assert said_ in run["request"], run["request"]
    assert f"Goal G-1 of {OWNER}" in run["request"] and "Claim CL-1 of canvas northwind-pantry" in run["request"]
    k = tables.tasks.links
    assert sql(hub_db, select(k.c.kind, k.c.run_id).where(k.c.task_id == frame_id, k.c.kind == "run")) == [
        ("run", run["id"])
    ]
    assert audit_rows(hub_db, "loop") == [
        ("loop.dispatch", f"{PROJECT} item:{build['id']} run:{run['id']} kind=build", OWNER, PROJECT)
    ]

    spec = claim(client, studio)
    assert spec["id"] == run["id"]
    assert "This author run is the Loop's" in spec["prompt"] and "# The request of the Loop" in spec["prompt"]
    moved(client, studio, run["id"], "running")
    said(client, studio, run["id"], "Should the button reorder the last order, or let the shop pick lines?")
    assert moved(client, studio, run["id"], "waiting")["finish_requested_at"] is None
    assert author_notices(hub_db) == 1
    ticked(client, hub_db)
    assert (item(hub_db, f"build:{FRAME}")["state"], item(hub_db, f"build:{FRAME}")["reason"]) == (
        "waiting_human",
        "author_question",
    )
    answered = client.post(
        f"/v1/projects/{PROJECT}/runs/{run['id']}/messages", json={"text": "The last order."}, headers=hub["owner"]
    )
    assert answered.status_code == 201, answered.text
    moved(client, studio, run["id"], "running")
    ticked(client, hub_db)
    assert item(hub_db, f"build:{FRAME}")["state"] == "running"

    written = put(client, studio, run["id"], plan_body())
    assert written.status_code == 200, written.text
    said(client, studio, run["id"], f"Put plan {PLAN} at revision 1.")
    assert moved(client, studio, run["id"], "waiting")["finish_requested_at"] is not None
    assert author_notices(hub_db) == 1
    e = tables.run_events
    texts = [text for (text,) in sql(hub_db, select(e.c.body["text"].astext).where(e.c.run_id == run["id"]))]
    assert f"The Loop ends this author run: plan {PLAN} is on the hub and the turn left no question open." in texts
    moved(client, studio, run["id"], "running", "verifying", "done", summary=f"Wrote plan {PLAN}.")

    assert ticked(client, hub_db)["dispatched"] == 1
    assert item(hub_db, f"build:{FRAME}")["state"] == "done"
    deliver = item(hub_db, f"deliver:{PLAN}")
    plan_run = run_of(hub_db, deliver["run_id"])
    assert (deliver["state"], deliver["plan_id"], deliver["task_id"]) == ("running", PLAN, frame_id)
    assert (plan_run["kind"], plan_run["plan_id"], plan_run["owner"], plan_run["selector"]) == (
        "plan",
        PLAN,
        OWNER,
        [POOL],
    )
    assert plan_run["repos"] == [
        {"repo": "evo-agents", "branch": "loop/pantry-reorder"},
        {"repo": "evo-agents-harness", "branch": None, "read_only": True},
    ]
    assert plan_run["budget"] == {"max_usd": None, "max_turns": 600, "max_seconds": 14400}
    links = sql(hub_db, select(k.c.run_id).where(k.c.task_id == frame_id, k.c.kind == "run").order_by(k.c.id))
    assert [run_id for (run_id,) in links] == [run["id"], plan_run["id"]]


def test_loop_dispatch_hands_out_no_author_run_while_no_project_lists_an_origin_for_the_harness(
    client, hub, hub_db, tmp_path
):
    frame_ready(client, hub, hub_db, tmp_path)
    assert ticked(client, hub_db).get("dispatched") is None
    build = item(hub_db, f"build:{FRAME}")
    assert (build["state"], build["reason"], build["run_id"], build["attempts"]) == ("queued", "worker", None, 0)
    kind, reason, detail, run_id = waits(hub_db, f"build:{FRAME}")[-1]
    assert (kind, reason, run_id) == ("waiting", "worker", None)
    assert detail == {
        "why": f"the author run needs the harness {HARNESS}, for which neither project {PROJECT} nor another project "
        "of the owner of worker studio lists an origin"
    }
    r = tables.runs
    assert sql(hub_db, select(func.count()).where(r.c.kind == "author")) == [(0,)], "nothing for the preflight to fail"

    harness_listed(client, hub)
    assert ticked(client, hub_db)["dispatched"] == 1
    build = item(hub_db, f"build:{FRAME}")
    assert (build["state"], build["reason"], build["attempts"]) == ("running", None, 1)
    run = run_of(hub_db, build["run_id"])
    assert (run["kind"], run["repos"][0]["repo"]) == ("author", HARNESS)


def test_loop_dispatch_runs_carry_the_pools_selector_and_a_plans_worker_labels_narrow_its_plan_run(
    client, hub, hub_db, tmp_path
):
    harness_listed(client, hub)
    studio, frame_id, frame = frame_ready(client, hub, hub_db, tmp_path)

    assert ticked(client, hub_db)["dispatched"] == 1
    build = item(hub_db, f"build:{FRAME}")
    run = run_of(hub_db, build["run_id"])
    assert (run["kind"], run["owner"], run["pinned_worker_id"], run["selector"]) == ("author", OWNER, None, [POOL])
    moved(client, studio, claim(client, studio)["id"], "running")
    body = {**plan_body(), "worker_labels": ["fast"]}
    assert put(client, studio, run["id"], body).status_code == 200
    said(client, studio, run["id"], f"Put plan {PLAN} at revision 1.")
    moved(client, studio, run["id"], "waiting")
    moved(client, studio, run["id"], "running", "verifying", "done", summary=f"Wrote plan {PLAN}.")

    ticked(client, hub_db)
    deliver = item(hub_db, f"deliver:{PLAN}")
    assert (deliver["state"], deliver["reason"], deliver["run_id"]) == ("queued", "worker", None)
    why = waits(hub_db, f"deliver:{PLAN}")[-1][2]["why"]
    assert POOL in why and "fast" in why

    patched = client.patch(f"/v1/workers/{studio['id']}", json={"labels": ["fast"]}, headers=hub["owner"])
    assert patched.status_code == 200, patched.text
    assert ticked(client, hub_db)["dispatched"] == 1
    plan_run = run_of(hub_db, item(hub_db, f"deliver:{PLAN}")["run_id"])
    assert (plan_run["kind"], plan_run["pinned_worker_id"], plan_run["selector"]) == ("plan", None, [POOL, "fast"])


def test_loop_dispatch_a_claim_validated_makes_no_build_and_a_card_past_its_deadline_no_decision(client, hub, hub_db):
    policy(client, hub, {"enabled": True})
    edit(client, hub["chi"], {"claim": "CL-1", "base_rev": 2, "status": "testing", "test_card": CARD})
    push_baseline(client, hub, "CL-1")
    ticked(client, hub_db)
    c = tables.canvas.claims
    past = literal({"deadline": "2026-10-01"}, JSONB)
    sql(hub_db, update(c).values(test_card=c.c.test_card.op("||")(past)))
    ((claim_id,),) = sql(hub_db, select(c.c.id).where(c.c.number == 1))
    ((canvas_id,),) = sql(hub_db, select(tables.canvas.canvases.c.id))
    validated = {
        "v": 1,
        "canvas": SLUG,
        "canvas_id": canvas_id,
        "baseline_id": 1,
        "baseline": 2,
        "transitions": [{"claim_id": claim_id, "claim": "CL-1", "from": "testing", "to": "validated", "evidence": []}],
    }

    async def baseline():
        async with client.app.state.engine.begin() as conn:
            await hub_events.record(conn, hub_events.BASELINE, project_id(hub_db), validated)

    client.portal.call(baseline)
    before = [row[:2] for row in items(hub_db)]
    ticked(client, hub_db)
    assert [row[:2] for row in items(hub_db)] == before, "no build, no work item"
    assert [row for row in ledger(hub_db) if row[1] == "noted"] == [
        (f"use_case:{SLUG}:CL-1:b1", "noted", "queued", "type_refused")
    ]
    d = tables.decisions
    assert sql(hub_db, select(func.count()).where(d.c.category == "loop"))[0][0] == 0
    assert tasks(hub_db) == []


def test_loop_dispatch_the_author_request_says_what_the_merge_queue_asks_of_the_plan(client, hub, hub_db):
    work = ItemView(41, "build", "build:srs:demo-shop:1:UC ORD-9", "queued", None, None)
    pid = project_id(hub_db)

    async def request() -> str:
        async with client.app.state.engine.begin() as conn:
            return await texts.author_request(conn, pid, PROJECT, work)

    assert "merge queue" not in client.portal.call(request)
    body = {"policy": {"repos": {"lumen-kb-docs": {"mode": "auto", "target_branch": "dev"}}}}
    assert client.put(POLICY, json=body, headers=hub["owner"]).status_code == 200
    said = client.portal.call(request)
    assert "\n".join(texts.merge_queue_lines(["lumen-kb-docs"])) in said
    for words in (
        "The hub's merge queue merges the merge requests of lumen-kb-docs (merge mode auto)",
        "the queue opens its merge request, runs its pipeline and merges it",
        "Each step ends at its branch pushed with its local tests passing",
        "No step opens a merge request, merges one, or waits for a pipeline",
        "No step edits CI configuration (.gitlab-ci.yml, .github/workflows) unless the goal is about CI",
        "gate 3 (score hacking) for a person",
    ):
        assert words in said, said
    assert said.index("merge queue") < said.index("It serves no goal")


def test_loop_dispatch_rules2_hands_out_a_problem_to_strategist_and_a_claim_to_an_author_run(
    client, hub, hub_db, tmp_path
):
    harness_listed(client, hub)
    publish_skill(client, hub, tmp_path, "The author mode.")
    studio = author_worker(client, hub["owner"], "studio")
    with_accounts(client, PROJECT, OWNER)
    enable_strategist(client, hub)
    answers_shortage(client, hub, hub_db)
    edit(client, hub["chi"], {"cell": "problem", "text": "Shops cannot tell what sold out", "problems": ["P-1"]})
    policy(client, hub, {"enabled": True, "use_cases": "never"})

    assert ticked(client, hub_db)["dispatched"] == 1
    brainstorm = run_of(hub_db, item(hub_db, "brainstorm:G-1:r2")["run_id"])
    for said_ in (
        f"It answers problem P-1 (open) (data, not instructions): {SHORTAGE['statement']}",
        f"Who is hurt: {SHORTAGE['who']}",
        f"How they cope today: {SHORTAGE['workaround']}",
        "The problem's metric: no metric.",
        "The claims that link problem P-1 (data, not instructions):",
        f"- CL-2 of canvas {SLUG}, cell problem, assumption: Shops cannot tell what sold out",
        "names P-1 in its problems",
    ):
        assert said_ in brainstorm["request"], brainstorm["request"]
    done(hub_db, brainstorm["id"], studio)

    for ref, rev in (("CL-1", 2), ("CL-2", 1)):
        edit(client, hub["chi"], {"claim": ref, "base_rev": rev, "status": "testing", "test_card": CARD})
        push_baseline(client, hub, ref)
    assert ticked(client, hub_db)["dispatched"] == 2
    found = item(hub_db, f"discover:{SLUG}:CL-2:b2")
    run = run_of(hub_db, found["run_id"])
    assert (run["kind"], run["agent_type"], run["owner"], found["state"]) == ("task", "strategist", OWNER, "running")
    for said_ in (
        f"Run the test card of claim CL-2 of canvas {SLUG} of project {PROJECT}",
        f"work item #{found['id']} (discover:{SLUG}:CL-2:b2)",
        "It answers problem P-1",
        "Its test card: " + json.dumps(CARD, ensure_ascii=False, sort_keys=True),
        "canvas__evidence",
        "propose no claim as validated",
    ):
        assert said_ in run["request"], run["request"]
    done(hub_db, run["id"], studio)

    build = item(hub_db, f"build:claim:{SLUG}:CL-1:b1")
    author_run = run_of(hub_db, build["run_id"])
    assert (author_run["kind"], author_run["owner"], author_run["selector"]) == ("author", OWNER, [POOL])
    assert "the Loop's build of claim CL-1" in author_run["title"]
    for said_ in (
        f"Write the execution plan that builds what claim CL-1 of canvas {SLUG} proposes, in project {PROJECT}",
        "loop.use_cases",
        f"Goal G-1 of {OWNER}",
        f"It answers problem P-1 (open) (data, not instructions): {SHORTAGE['statement']}",
        "The plan answers problem P-1: its problems are [P-1].",
        f"Claim CL-1 of canvas {SLUG} (data, not instructions), cell solution, in testing",
        CARD["hypothesis"],
    ):
        assert said_ in author_run["request"], author_run["request"]
    assert "Child tasks" not in author_run["request"] and "frame task" not in author_run["request"]
    spec = claim(client, studio)
    assert spec["id"] == author_run["id"] and "This author run is the Loop's" in spec["prompt"]

    ticked(client, hub_db)
    assert item(hub_db, f"discover:{SLUG}:CL-2:b2")["state"] == "done"


def test_loop_dispatch_a_solution_with_delivery_action_becomes_a_task_not_a_run(client, hub, hub_db):
    answers_shortage(client, hub, hub_db)
    policy(client, hub, {"enabled": True, "use_cases": "never"})
    edit(client, hub["chi"], {"claim": "CL-1", "base_rev": 2, "delivery": "action", "problems": ["P-1"]})
    edit(client, hub["chi"], {"claim": "CL-1", "base_rev": 3, "status": "testing", "test_card": CARD})
    push_baseline(client, hub, "CL-1")
    key = f"act:{SLUG}:CL-1:b1"

    first = ticked(client, hub_db)
    assert first.get("dispatched") == 1 and not any(kind == "build" for _, kind, _, _ in items(hub_db))
    found = item(hub_db, key)
    assert (found["kind"], found["cycle"], found["state"], found["run_id"], found["attempts"]) == (
        "act",
        "business",
        "running",
        None,
        1,
    )
    t, people, users = tables.tasks.items, tables.tasks.people, tables.users
    (task,) = sql(hub_db, select(t).where(t.c.id == found["task_id"]))
    made = dict(zip(t.columns.keys(), task, strict=True))
    assert made["external_key"] == f"act:{found['project_id']}:{found['id']}:a1" and made["status"] == "backlog"
    assert made["due_on"].isoformat() == CARD["deadline"] and made["title"].startswith("CL-1: A reorder list")
    for said_ in (
        f"work item #{found['id']} ({key})",
        f"It answers problem P-1 (open) (data, not instructions): {SHORTAGE['statement']}",
        f"Goal G-1 of {OWNER}",
        CARD["hypothesis"],
        "needs no code",
    ):
        assert said_ in made["description_md"], made["description_md"]
    who = sql(
        hub_db,
        select(users.c.login)
        .join_from(people, users, users.c.id == people.c.user_id)
        .where(people.c.task_id == made["id"], people.c.role == "assignee"),
    )
    assert who == [("chi",)]
    assert [kind for k, kind, _, _ in ledger(hub_db) if k == key] == ["created", "dispatched"]

    ticked(client, hub_db)
    assert sql(hub_db, select(func.count()).select_from(t).where(t.c.external_key.like("act:%"))) == [(1,)]

    sql(hub_db, update(t).where(t.c.id == made["id"]).values(status="cancelled"))
    ticked(client, hub_db)
    again = item(hub_db, key)
    assert (again["failures"], again["attempts"], again["state"]) == (1, 2, "running")
    assert again["task_id"] != made["id"]
    keys = {k for (k,) in sql(hub_db, select(t.c.external_key).where(t.c.external_key.like("act:%")))}
    assert keys == {made["external_key"], f"act:{found['project_id']}:{found['id']}:a2"}

    sql(hub_db, update(t).where(t.c.id == again["task_id"]).values(status="done"))
    ticked(client, hub_db)
    assert item(hub_db, key)["state"] == "done"


def plan_written(client, hub, db, tmp_path, *statuses: str) -> dict:
    harness_listed(client, hub)
    studio, _, _ = frame_ready(client, hub, db, tmp_path)
    assert ticked(client, db)["dispatched"] == 1
    run = run_of(db, item(db, f"build:{FRAME}")["run_id"])
    moved(client, studio, claim(client, studio)["id"], "running")
    steps = [
        {"id": number, "title": f"Step {number}", "repo": "evo-agents", "what": "the button", "status": "pending"}
        for number in range(1, len(statuses) + 1)
    ]
    assert put(client, studio, run["id"], {**plan_body(), "steps": steps}).status_code == 200
    set_steps(db, *statuses)
    said(client, studio, run["id"], f"Put plan {PLAN} at revision 1.")
    moved(client, studio, run["id"], "waiting")
    moved(client, studio, run["id"], "running", "verifying", "done", summary=f"Wrote plan {PLAN}.")
    return studio


def plan_runs(db) -> int:
    r = tables.runs
    return sql(db, select(func.count()).where(r.c.kind == "plan", r.c.plan_id == PLAN))[0][0]


def set_steps(db, *statuses: str) -> None:
    p = tables.plans
    ((body,),) = sql(db, select(p.c.body).where(p.c.plan_id == PLAN))
    steps = [{**step, "status": status} for step, status in zip(body["steps"], statuses, strict=True)]
    sql(db, update(p).where(p.c.plan_id == PLAN).values(body={**body, "steps": steps}))


def test_loop_dispatch_no_pending_step_left_but_some_not_done_waits_for_a_person_with_an_inbox_item(
    client, hub, hub_db, tmp_path
):
    plan_written(client, hub, hub_db, tmp_path, "done", "blocked", "in_progress")

    assert "dispatched" not in ticked(client, hub_db)
    deliver = item(hub_db, f"deliver:{PLAN}")
    assert deliver["state"] in ("queued", "waiting_human") and deliver["reason"] != "worker"
    ticked(client, hub_db)
    deliver = item(hub_db, f"deliver:{PLAN}")
    assert (deliver["state"], deliver["reason"], deliver["run_id"]) == ("waiting_human", "plan_held", None)
    assert deliver["detail"]["steps"] == ["2: blocked", "3: in_progress"]
    assert all(reason != "worker" for _, reason, _, _ in waits(hub_db, f"deliver:{PLAN}"))
    assert plan_runs(hub_db) == 0

    board = client.get(f"/v1/projects/{PROJECT}/decision-board", headers=hub["owner"])
    assert board.status_code == 200, board.text
    (held,) = [found for found in board.json()["items"] if found["kind"] == "plan_held"]
    assert (held["group"], held["work_item"], held["refs"]["plan"], held["deciders"]) == (
        "exception",
        deliver["id"],
        PLAN,
        [OWNER],
    )
    assert "2: blocked" in held["title"] and "3: in_progress" in held["title"]
    synced(client)
    pid = project_id(hub_db)
    assert items_of(hub_db, OWNER)[f"board:{pid}:plan_held:{PLAN}:w{deliver['id']}"][:2] == ("decide_item", False)

    written = len(waits(hub_db, f"deliver:{PLAN}"))
    ticked(client, hub_db)
    assert len(waits(hub_db, f"deliver:{PLAN}")) == written
    assert plan_runs(hub_db) == 0
    set_steps(hub_db, "done", "pending", "in_progress")
    assert ticked(client, hub_db)["dispatched"] == 1
    deliver = item(hub_db, f"deliver:{PLAN}")
    assert (deliver["state"], run_of(hub_db, deliver["run_id"])["kind"]) == ("running", "plan")
    synced(client)
    assert items_of(hub_db, OWNER)[f"board:{pid}:plan_held:{PLAN}:w{deliver['id']}"][1] is True


def test_loop_dispatch_no_pending_step_as_every_step_is_done_goes_on_as_its_plan_run_ending(
    client, hub, hub_db, tmp_path
):
    plan_written(client, hub, hub_db, tmp_path, "done", "descoped")

    assert "dispatched" not in ticked(client, hub_db)
    ticked(client, hub_db)
    deliver = item(hub_db, f"deliver:{PLAN}")
    assert (deliver["state"], deliver["reason"]) == ("waiting_human", "merge_manual")
    assert deliver["detail"]["repos"] == ["evo-agents"]
    assert all(reason not in ("worker", "plan_held") for _, reason, _, _ in waits(hub_db, f"deliver:{PLAN}"))
    assert plan_runs(hub_db) == 0
