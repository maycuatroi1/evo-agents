from __future__ import annotations

import asyncio

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects import postgresql

from evo_agents.hub import hub_events
from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.ops.service.queue import ops_pass
from evo_agents.hub.server.runs.repository import local as local_runs
from evo_agents.hub.server.runs.service.dispatch import insert_run
from evo_agents.hub.sessions.facets import job as facet_job
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_runs import OWNER, PLAN, PROJECT, add_worker, client, hub  # noqa: F401 (fixtures)


def project_id(db) -> int:
    p = tables.projects
    return sql(db, select(p.c.id).where(p.c.name == PROJECT))[0][0]


def system(db, ops: dict | None, *, default: bool = True) -> None:
    spec = {"schema": "evo-agent-system/1", "name": "Ops", "nodes": [], "edges": []}
    if ops is not None:
        spec["ops"] = ops
    s = tables.agent_systems
    found = sql(db, select(s.c.id).where(s.c.project_id == project_id(db), s.c.slug == "ops"))
    if found:
        sql(db, update(s).values(spec=spec, is_default=default).where(s.c.id == found[0][0]))
    else:
        values = {"project_id": project_id(db), "slug": "ops", "name": "Ops", "spec": spec, "is_default": default}
        sql(db, insert(s).values(**values))


def record(client, db, kind: str, **payload) -> int:
    async def write(engine):
        async with engine.begin() as conn:
            return await hub_events.record(conn, kind, project_id(db), {"v": 1, **payload})

    return client.portal.call(write, client.app.state.engine)


def failed(client, db, run_id: int, cause: str, worker_id: int = 7) -> int:
    payload = {"run_id": run_id, "run_kind": "chat", "state": "failed", "failure_cause": cause, "worker_id": worker_id}
    return record(client, db, hub_events.RUN_ENDED, **payload)


NO_TIER0 = {"redelivered": 0, "orchestrated": 0, "read": 0, "stalled": 0, "queued_long": 0}


def run_pass(client, rules=None) -> dict:
    return client.portal.call(ops_pass, client.app.state.engine, rules)


def batches(db) -> list[tuple]:
    b, i = tables.ops_batches, tables.ops_items
    pending = select(func.count()).where(i.c.batch_id == b.c.id, i.c.state == "pending").scalar_subquery()
    return sql(db, select(b.c.key, b.c.state, pending, b.c.run_id).order_by(b.c.id))


def due(db) -> None:
    b = tables.ops_batches
    sql(db, update(b).values(closes_at=func.now()).where(b.c.state == "open"))


def test_off_by_default_and_turning_on_reads_no_past_event(client, hub, hub_db):
    system(hub_db, None)
    failed(client, hub_db, 101, "checkout")
    assert run_pass(client)["queued"] == 0
    assert not sql(hub_db, select(tables.ops_cursors.c.project_id))
    system(hub_db, {"enabled": True})
    assert run_pass(client)["queued"] == 0, "the pass that turns it on starts at the newest event"
    assert not batches(hub_db)
    failed(client, hub_db, 102, "checkout")
    assert run_pass(client)["queued"] == 1
    system(hub_db, {"enabled": False})
    failed(client, hub_db, 103, "checkout")
    assert run_pass(client)["queued"] == 0
    assert not sql(hub_db, select(tables.ops_cursors.c.project_id)), "off drops the cursor"


def test_only_the_default_system_turns_the_queue_on(client, hub, hub_db):
    system(hub_db, {"enabled": True}, default=False)
    run_pass(client)
    failed(client, hub_db, 151, "checkout")
    assert run_pass(client)["queued"] == 0, "ops on in a system that is not the default"
    assert not sql(hub_db, select(tables.ops_cursors.c.project_id))


def test_events_gather_by_cause_key_and_a_batch_closes_after_its_debounce(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    failed(client, hub_db, 201, "checkout", worker_id=7)
    failed(client, hub_db, 202, "checkout", worker_id=7)
    failed(client, hub_db, 203, "checkout", worker_id=8)
    record(client, hub_db, hub_events.RUN_PARKED, run_id=204, run_kind="chat", state="parked", worker_id=7)
    healthy = {"worker_id": 7, "disk": "ok", "disk_free_pct": 40, "logins": {"claude-code": "ok"}}
    record(client, hub_db, hub_events.WORKER_HEALTH, **healthy)
    record(client, hub_db, hub_events.WORKER_HEALTH, **{**healthy, "logins": {"codex": "unauthorized"}})
    assert run_pass(client)["queued"] == 4, "a parked run and a healthy worker are no item"
    assert batches(hub_db) == [
        ("run.ended|checkout|worker:7", "open", 2, None),
        ("run.ended|checkout|worker:8", "open", 1, None),
        ("worker.health|login:codex:unauthorized|worker:7", "open", 1, None),
    ]
    assert run_pass(client) == {**NO_TIER0, "queued": 0, "ready": 0, "empty": 0}, "not before the debounce"
    due(hub_db)
    assert run_pass(client) == {**NO_TIER0, "queued": 0, "ready": 3, "empty": 0}
    failed(client, hub_db, 205, "checkout", worker_id=7)
    run_pass(client)
    assert batches(hub_db)[-1] == ("run.ended|checkout|worker:7", "open", 1, None), "a new batch for the same key"


def asked(client, db, run_id: int, decision_id: int, category: str, asked_of: int = 1) -> int:
    payload = {"run_id": run_id, "decision_id": decision_id, "category": category, "asked_of": asked_of}
    return record(client, db, hub_events.DECISION_OPENED, **payload)


def closes_at(db) -> list:
    b = tables.ops_batches
    return [row[0] for row in sql(db, select(b.c.closes_at).order_by(b.c.id))]


def test_the_questions_a_run_asks_at_once_are_one_batch_whatever_their_category(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    asked(client, hub_db, 301, 31, "credential")
    run_pass(client)
    first = closes_at(hub_db)
    asked(client, hub_db, 301, 32, "scope")
    asked(client, hub_db, 301, 33, "question")
    assert run_pass(client)["queued"] == 2
    assert batches(hub_db) == [("decision.opened|asked|user:1|run:301", "open", 3, None)]
    assert closes_at(hub_db) == first, "a question that joins does not move the close"
    i = tables.ops_items
    assert [row[0] for row in sql(hub_db, select(i.c.cause).order_by(i.c.id))] == ["credential", "scope", "question"]
    b = tables.ops_batches
    assert sql(hub_db, select(b.c.cause)) == [("asked",)]


def test_a_question_after_its_batch_closed_opens_a_new_one(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    asked(client, hub_db, 311, 41, "credential")
    asked(client, hub_db, 311, 42, "scope")
    run_pass(client)
    due(hub_db)
    assert run_pass(client)["ready"] == 1
    asked(client, hub_db, 311, 43, "scope")
    run_pass(client)
    assert batches(hub_db)[-1] == ("decision.opened|asked|user:1|run:311", "open", 1, None)
    assert len(batches(hub_db)) == 2


def test_questions_of_other_subjects_stay_in_their_own_batches(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    asked(client, hub_db, 321, 51, "scope", asked_of=1)
    asked(client, hub_db, 322, 52, "scope", asked_of=2)
    failed(client, hub_db, 321, "agent", worker_id=7)
    run_pass(client)
    assert sorted(row[0] for row in batches(hub_db)) == [
        "decision.opened|asked|user:1|run:321",
        "decision.opened|asked|user:2|run:322",
        "run.ended|agent|worker:7",
    ]


def test_two_runs_asking_the_same_person_keep_two_batches(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    asked(client, hub_db, 331, 61, "scope")
    asked(client, hub_db, 332, 62, "question")
    asked(client, hub_db, 332, 63, "scope")
    run_pass(client)
    assert batches(hub_db) == [
        ("decision.opened|asked|user:1|run:331", "open", 1, None),
        ("decision.opened|asked|user:1|run:332", "open", 2, None),
    ]


def test_two_runs_of_one_plan_keep_two_batches(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    first, second = a_run(client, hub_db, "failed"), a_run(client, hub_db, "failed")
    r = tables.runs
    sql(hub_db, update(r).values(plan_id=PLAN, plan_revision=1).where(r.c.id.in_((first, second))))
    asked(client, hub_db, first, 71, "scope")
    asked(client, hub_db, second, 72, "scope")
    run_pass(client)
    assert batches(hub_db) == [
        (f"decision.opened|asked|plan:{PLAN}|run:{first}", "open", 1, None),
        (f"decision.opened|asked|plan:{PLAN}|run:{second}", "open", 1, None),
    ]


def test_a_question_with_no_run_keeps_its_category_in_its_key(client, hub, hub_db):
    system(hub_db, {"enabled": True, "debounce_minutes": 5, "max_items": 20})
    run_pass(client)
    record(client, hub_db, hub_events.DECISION_OPENED, decision_id=81, category="scope", asked_of=1)
    record(client, hub_db, hub_events.DECISION_OPENED, decision_id=82, category="question", asked_of=1)
    record(client, hub_db, hub_events.DECISION_OPENED, decision_id=83, category="scope", asked_of=1)
    run_pass(client)
    assert batches(hub_db) == [
        ("decision.opened|scope|user:1", "open", 2, None),
        ("decision.opened|question|user:1", "open", 1, None),
    ]
    b = tables.ops_batches
    assert sql(hub_db, select(b.c.cause).order_by(b.c.id)) == [("scope",), ("question",)]


def test_a_batch_closes_at_max_items(client, hub, hub_db):
    system(hub_db, {"enabled": True, "max_items": 2})
    run_pass(client)
    for run_id in (301, 302, 303):
        failed(client, hub_db, run_id, "lease_lost")
    run_pass(client)
    assert [(state, pending) for _, state, pending, _ in batches(hub_db)] == [("ready", 2), ("open", 1)]


def test_items_tier_0_handled_leave_and_an_emptied_batch_closes_without_a_run(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)

    async def handles_404(conn, project, event):
        return event.payload.get("run_id") == 404

    failed(client, hub_db, 401, "network")
    failed(client, hub_db, 402, "network")
    failed(client, hub_db, 404, "network")
    assert run_pass(client, (handles_404,))["queued"] == 2, "an event a rule of tier 0 handled is no item"

    async def settle(engine):
        async with engine.begin() as conn:
            return await ops_queue.settle(conn, project_id(hub_db), by="tier0:rerun", run_ids=[401, 402])

    assert client.portal.call(settle, client.app.state.engine) == 2
    due(hub_db)
    assert run_pass(client) == {**NO_TIER0, "queued": 0, "ready": 0, "empty": 1}
    assert batches(hub_db) == [("run.ended|network|worker:7", "empty", 0, None)]
    i = tables.ops_items
    assert sql(hub_db, select(i.c.run_id, i.c.handled_by).order_by(i.c.id)) == [
        (401, "tier0:rerun"),
        (402, "tier0:rerun"),
    ]


def owner_id(db) -> int:
    u = tables.users
    return sql(db, select(u.c.id).where(u.c.login == OWNER))[0][0]


def a_run(client, db, state: str, *, mode: str = "headless") -> int:
    owner = owner_id(db)
    values = {"kind": "author", "project_id": project_id(db), "title": "Loop", "dispatched_by": owner}
    values |= {"requested_runtime": "claude-code", "runtime": "claude-code", "mode": mode, "approval": "auto"}
    values |= {"timeout_s": 600, "request": "Write the plan"}
    values["repos"] = [{"repo": "evo-agents-harness", "branch": None}]

    async def made() -> int:
        async with client.app.state.engine.begin() as conn:
            return await insert_run(conn, values)

    run_id = client.portal.call(made)
    r = tables.runs
    if state != "queued":
        sql(db, update(r).values(state=state, error="stopped", finished_at=func.now()).where(r.c.id == run_id))
    return run_id


def test_a_run_back_before_its_batch_closes_leaves_it(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    back, still = a_run(client, hub_db, "queued"), a_run(client, hub_db, "failed")
    failed(client, hub_db, back, "agent")
    failed(client, hub_db, still, "agent")
    failed(client, hub_db, 9901, "agent")
    assert run_pass(client)["queued"] == 3
    due(hub_db)
    assert run_pass(client)["ready"] == 1
    i = tables.ops_items
    assert sql(hub_db, select(i.c.run_id, i.c.state, i.c.handled_by).order_by(i.c.id)) == [
        (back, "handled", "recovered"),
        (still, "pending", None),
        (9901, "pending", None),
    ], "a run back in the queue leaves; one still failed, or one the hub does not know, stays"


def a_local_run(client, db) -> int:
    values = {"project_id": project_id(db), "kind": "local", "title": "mac: ~/lumen-api", "session_id": "s1"}
    values |= {"dispatched_by": owner_id(db), "requested_runtime": "claude-code", "runtime": "claude-code"}
    values |= {"mode": "interactive", "approval": "auto", "timeout_s": 86400, "state": "running"}
    values |= {"machine": "mac", "cwd": "~/lumen-api", "claude_email": "owner@lumenops.example"}
    values["last_activity_at"] = func.now()

    async def made() -> int:
        async with client.app.state.engine.begin() as conn:
            return await local_runs.insert_local(conn, values)

    return client.portal.call(made)


def test_a_decision_the_owner_was_told_at_once_is_no_item_and_a_held_one_is(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    for decision_id, held in ((1, False), (2, True)):
        asked = {"decision_id": decision_id, "category": "scope", "run_id": 341, "asked_of": 1, "held": held}
        record(client, hub_db, hub_events.DECISION_OPENED, **asked)
    assert run_pass(client)["queued"] == 1
    i = tables.ops_items
    assert sql(hub_db, select(i.c.decision_id)) == [(2,)]


def test_a_decision_of_a_session_the_owner_drives_is_no_item(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    local = a_local_run(client, hub_db)
    driven = a_run(client, hub_db, "queued", mode="interactive")
    unattended = a_run(client, hub_db, "queued")
    for decision_id, run_id in enumerate((local, driven, unattended), start=1):
        asked = {"decision_id": decision_id, "category": "question", "run_id": run_id, "asked_of": 1}
        record(client, hub_db, hub_events.DECISION_OPENED, **asked)
    assert run_pass(client)["queued"] == 1
    i = tables.ops_items
    assert sql(hub_db, select(i.c.run_id, i.c.decision_id)) == [(unattended, 3)]


def test_read_ops_defaults_and_bounds():
    assert ops_queue.read_ops(None) == ops_queue.OpsConfig(enabled=False, debounce_minutes=5, max_items=20)
    assert ops_queue.read_ops({"schema": "evo-agent-system/1"}).enabled is False, "a spec from before ops"
    found = ops_queue.read_ops({"ops": {"enabled": True, "debounce_minutes": -3, "max_items": "x"}})
    assert (found.enabled, found.debounce_minutes, found.max_items) == (True, 5, 20)


def test_a_login_the_worker_holds_by_lease_is_no_item_and_a_failing_one_is(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    payload = {"worker_id": 7, "disk": "ok", "disk_free_pct": 40}
    record(client, hub_db, hub_events.WORKER_HEALTH, **payload, logins={"claude-code": "leased", "opencode": "ok"})
    assert run_pass(client)["queued"] == 0, "leased is no item"
    assert not batches(hub_db)
    record(client, hub_db, hub_events.WORKER_HEALTH, **payload, logins={"claude-code": "unauthorized"})
    record(client, hub_db, hub_events.WORKER_HEALTH, **payload, logins={"claude-code": "missing", "codex": "leased"})
    assert run_pass(client)["queued"] == 2
    assert [key for key, *_ in batches(hub_db)] == [
        "worker.health|login:claude-code:unauthorized|worker:7",
        "worker.health|login:claude-code:missing|worker:7",
    ]
    assert ops_queue.health_causes({"logins": {"claude-code": "leased", "codex": "unknown"}}) == [], (
        "a timeout is no item"
    )
    assert ops_queue.health_causes({"logins": {"codex": "unauthorized"}}) == ["login:codex:unauthorized"]


def test_a_low_disk_of_workers_on_one_machine_is_one_batch_keyed_by_the_machine(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    one, two = (add_worker(client, hub["owner"], name, pool=None) for name in ("ea-one", "ea-two"))
    low = {"disk": "low", "disk_free_pct": 5, "logins": {"claude-code": "ok"}}
    for worker in (one, two):
        record(client, hub_db, hub_events.WORKER_HEALTH, worker_id=worker["id"], **low)
    record(client, hub_db, hub_events.WORKER_HEALTH, worker_id=9999, **low)
    record(
        client, hub_db, hub_events.WORKER_HEALTH, worker_id=one["id"], **{**low, "logins": {"claude-code": "missing"}}
    )
    assert run_pass(client)["queued"] == 4
    assert batches(hub_db) == [
        ("worker.health|disk_low|host:mac-mini.local", "open", 2, None),
        ("worker.health|disk_low|worker:9999", "open", 1, None),
        (f"worker.health|disk_low,login:claude-code:missing|worker:{one['id']}", "open", 1, None),
    ]


def bound_secret(db, name: str, env_var: str) -> int:
    u, s = tables.users, tables.secrets
    owner_id = sql(db, select(u.c.id).where(u.c.login == OWNER))[0][0]
    sealed = {"sealed": b"x" * 32, "nonce": b"n" * 12, "key_id": "0123abcd"}
    made = insert(s).values(owner_id=owner_id, name=name, kind="env", env_var=env_var, **sealed).returning(s.c.id)
    secret_id = sql(db, made)[0][0]
    sql(db, insert(tables.secret_bindings).values(secret_id=secret_id, project_id=project_id(db)))
    return secret_id


def test_a_login_the_hub_would_lease_an_account_of_or_no_run_uses_is_no_item(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    runtimes = {"claude-code": {"available": True}, "opencode": {"available": True}, "codex": {"available": False}}
    worker = add_worker(client, hub["owner"], "node", runtimes=runtimes)
    health = {"worker_id": worker["id"], "disk": "ok", "disk_free_pct": 40}
    out = {"claude-code": "unauthorized", "codex": "missing", "opencode": "unauthorized"}
    record(client, hub_db, hub_events.WORKER_HEALTH, **health, logins=out)
    assert run_pass(client)["queued"] == 1
    assert batches(hub_db)[-1][0] == f"worker.health|login:opencode:unauthorized|worker:{worker['id']}"

    bound_secret(hub_db, "openai", "OPENAI_API_KEY")
    w = tables.workers
    sql(hub_db, update(w).values(runtimes={**runtimes, "codex": {"available": True}}).where(w.c.id == worker["id"]))
    out = {"claude-code": "unauthorized", "codex": "unauthorized", "opencode": "unauthorized"}
    record(client, hub_db, hub_events.WORKER_HEALTH, **health, logins=out)
    assert run_pass(client)["queued"] == 1
    assert batches(hub_db)[-1][0].startswith("worker.health|login:codex:unauthorized,login:opencode:unauthorized|")

    bound_secret(hub_db, "zhipu-glm", "ZHIPU_API_KEY")
    record(client, hub_db, hub_events.WORKER_HEALTH, **health, logins=out)
    assert run_pass(client)["queued"] == 1
    assert batches(hub_db)[-1][0] == f"worker.health|login:codex:unauthorized|worker:{worker['id']}"

    sql(hub_db, update(w).values(pool_id=None).where(w.c.id == worker["id"]))
    record(client, hub_db, hub_events.WORKER_HEALTH, **health, logins=out)
    assert run_pass(client)["queued"] == 1
    assert batches(hub_db)[-1][0] == f"worker.health|login:claude-code:unauthorized|worker:{worker['id']}"


def test_the_runtimes_an_account_logs_in():
    assert ops_queue.lease_runtimes("CLAUDE_CODE_OAUTH_TOKEN") == {"claude-code"}
    assert ops_queue.lease_runtimes("ANTHROPIC_API_KEY") == {"claude-code", "opencode"}
    assert ops_queue.lease_runtimes("OPENAI_API_KEY") == {"codex", "opencode"}
    assert ops_queue.lease_runtimes("ZHIPU_API_KEY") == {"opencode"}
    assert ops_queue.lease_runtimes("gateway:glm") == {"claude-code", "codex", "opencode"}, "a provider account"
    assert ops_queue.lease_runtimes("GH_TOKEN") == set()
    assert ops_queue.lease_runtimes(None) == set()


def test_a_pass_over_many_events_survives_psycopg_preparing_the_batch_insert(client, hub, hub_db):
    system(hub_db, {"enabled": True, "max_items": 1000})
    run_pass(client)
    for n in range(40):
        failed(client, hub_db, 400 + n, "lease_lost", worker_id=1000 + n)
    assert run_pass(client)["queued"] == 40
    assert len(batches(hub_db)) == 40


def test_the_other_upserts_on_a_partial_index_name_its_predicate_as_a_literal():

    class Conn:
        async def execute(self, statement):
            raise LookupError(compiled(statement))

    with pytest.raises(LookupError) as local:
        asyncio.run(local_runs.insert_local(Conn(), {"project_id": 1, "session_id": "s", "kind": "local"}))
    assert "ON CONFLICT (project_id, session_id) WHERE kind = 'local'" in str(local.value)
    values = {"source": "run", "fingerprint": "f", "version": 1, "body": {}}
    run = facet_job.Todo(kind="run", source="run", project_id=1, run_id=2)
    session = facet_job.Todo(kind="session", source="digest", project_id=1, session_id="s")
    assert "ON CONFLICT (run_id) WHERE kind = 'run'" in compiled(facet_job._upsert(run, values, ("body",)))
    assert "WHERE kind = 'session'" in compiled(facet_job._upsert(session, values, ("body",)))


def compiled(statement) -> str:
    return str(statement.compile(dialect=postgresql.psycopg.dialect()))


def test_a_login_the_hub_leases_before_its_batch_closes_leaves_it(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    runtimes = {"claude-code": {"available": True}, "opencode": {"available": True}}
    worker = add_worker(client, hub["owner"], "fresh", runtimes=runtimes)
    out = {"worker_id": worker["id"], "disk": "ok", "disk_free_pct": 40, "logins": {"opencode": "unauthorized"}}
    record(client, hub_db, hub_events.WORKER_HEALTH, **out)
    assert run_pass(client)["queued"] == 1
    due(hub_db)
    assert run_pass(client)["ready"] == 1, "a worker logged out with no lease stays an item"

    record(client, hub_db, hub_events.WORKER_HEALTH, **out)
    record(client, hub_db, hub_events.WORKER_HEALTH, **{**out, "disk": "low", "disk_free_pct": 3})
    assert run_pass(client)["queued"] == 2
    bound_secret(hub_db, "zhipu-glm", "ZHIPU_API_KEY")
    due(hub_db)
    assert run_pass(client)["ready"] == 1
    i = tables.ops_items
    assert sql(hub_db, select(i.c.cause, i.c.state, i.c.handled_by).order_by(i.c.id)) == [
        ("login:opencode:unauthorized", "pending", None),
        ("login:opencode:unauthorized", "handled", "recovered"),
        ("disk_low,login:opencode:unauthorized", "pending", None),
    ]
    assert [state for _, state, *_ in batches(hub_db)] == ["ready", "empty", "ready"]
