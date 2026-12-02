"""Outages of a Git remote on the hub (``evo_agents.hub.server.runs.service.remote_outages``), step 4 of plan
runs-survive-bad-machines.

The incident replayed: the TLS certificate of the remote of a project's repo expired, and eleven runs on three workers,
older daemons, failed with cause ``checkout``. The hub reads each as ``remote_unavailable``, opens one outage of the
host, tells the owner once, opens no triage chat, ends each run ``lost`` with its next attempt queued, and holds those
in the queue, saying why; a worker probes the remote, and once a probe reaches it the outage ends and a held run is
claimed. A failure that is not a certificate's opens an outage only once a second machine fails to reach the host."""

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_plans import origin_of
from tests.hub.test_queued_candidates import by_name, candidates
from tests.hub.test_runs import PROJECT, add_worker, beat, claim, client, hub, report  # noqa: F401
from tests.hub.test_triage import count

HOST = "git.example.org"  # the host of the origin of repo evo-agents (test_plans.origin_of)
ORIGIN = origin_of("evo-agents")
TLS = f"git fetch failed (128): fatal: unable to access '{ORIGIN}/': SSL certificate problem: certificate has expired"
DNS = f"git fetch failed (128): fatal: unable to access '{ORIGIN}/': Could not resolve host: {HOST}"
PLAN = "outage"
STEPS = 11


def outage_plan() -> dict:
    steps = [
        {"id": key, "title": f"Part {key}", "repo": "evo-agents", "what": f"part {key}", "status": "pending"}
        for key in range(1, STEPS + 1)
    ]
    return {
        "id": PLAN,
        "goal": "Ship the parts.",
        "repos": [{"repo": "evo-agents", "branch": "feat/parts", "status": "pending"}],
        "steps": steps,
    }


def dispatched_parts(client, headers, steps) -> list[int]:  # noqa: F811
    pushed = client.put(f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": outage_plan()}, headers=headers)
    assert pushed.status_code == 200, pushed.text
    body = {"plan_id": PLAN, "steps": list(steps)}
    response = client.post(f"/v1/projects/{PROJECT}/runs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return [run["id"] for run in response.json()]


def outages(db) -> list[tuple]:
    o = tables.remote_outages
    return sql(db, select(o.c.id, o.c.host, o.c.kind, o.c.ended_at, o.c.notified_at).order_by(o.c.id))


def on_machine(db, worker: dict, machine: str) -> None:
    """``worker`` on a machine of its own: every test worker has the same hostname."""
    w = tables.workers
    sql(db, update(w).values(machine=machine).where(w.c.id == worker["id"]))


def failed(client, worker: dict, run_id: int, error: str, cause: str = "checkout") -> None:  # noqa: F811
    said = report(client, worker, run_id, "failed", error=error, failure_cause=cause)
    assert said.status_code == 200, said.text


def test_an_expired_certificate_on_eleven_runs_is_one_outage_one_notice_no_triage_and_runs_held(client, hub, hub_db):  # noqa: F811
    run_ids = dispatched_parts(client, hub["owner"], range(1, STEPS + 1))
    workers = [add_worker(client, hub["owner"], f"mini-{n}", slots=4) for n in range(3)]
    held: dict[int, dict] = {}
    for worker in workers:
        for _ in range(4):
            run = claim(client, worker)
            if run is not None:
                held[run["id"]] = worker
    assert sorted(held) == sorted(run_ids)

    for run_id, worker in held.items():  # older daemons: the line of git, cause checkout
        failed(client, worker, run_id, TLS)

    ((outage_id, host, kind, ended_at, notified_at),) = outages(hub_db)
    assert (host, kind, ended_at) == (HOST, "tls", None) and notified_at is not None
    n = tables.notifications
    told = sql(hub_db, select(n.c.details, n.c.link).where(n.c.run_id.in_(run_ids)))
    assert len(told) == 1
    assert told[0][0]["remote_outage_id"] == outage_id and told[0][0]["host"] == HOST
    assert count(hub_db, tables.run_triage) == 0
    r = tables.runs
    assert sql(hub_db, select(func.count()).where(r.c.kind == "chat"))[0][0] == 0
    ends = sql(hub_db, select(r.c.state, r.c.failure_cause, r.c.error).where(r.c.id.in_(run_ids)))
    assert {(state, cause) for state, cause, _ in ends} == {("lost", "remote_unavailable")}
    assert all(error.endswith(f"remote {HOST} unavailable (tls)") for _, _, error in ends)
    queued = sql(hub_db, select(r.c.id).where(r.c.parent_run_id.in_(run_ids), r.c.state == "queued"))
    assert len(queued) == STEPS

    for worker in workers:  # held: no worker claims a run of the remote, lost runs or not
        assert claim(client, worker) is None
    reasons = by_name(candidates(client, hub["owner"], queued[0][0]))["mini-0"]["reasons"]
    assert any(f"remote {HOST}" in reason and f"outage #{outage_id}" in reason for reason in reasons), reasons

    # an older daemon is never asked to probe; one of feature remote_probes is, once in REMOTE_PROBE_SECONDS
    assert "remote_probes" not in beat(client, workers[0])
    answer = beat(client, workers[0], features=[runs.REMOTE_PROBES])
    (probe,) = answer["remote_probes"]  # the origin of a repo of the project on the host: any one of them
    assert (probe["id"], probe["host"]) == (outage_id, HOST) and probe["origin"].startswith(f"https://{HOST}/")
    assert "remote_probes" not in beat(client, workers[1], features=[runs.REMOTE_PROBES])

    failing = [{"id": outage_id, "ok": False, "error": "SSL certificate problem: certificate has expired"}]
    beat(client, workers[0], features=[runs.REMOTE_PROBES], remote_probes=failing)
    assert outages(hub_db)[0][3] is None
    assert claim(client, workers[0]) is None

    beat(client, workers[0], features=[runs.REMOTE_PROBES], remote_probes=[{"id": outage_id, "ok": True}])
    assert outages(hub_db)[0][3] is not None
    run = claim(client, workers[0])
    assert run is not None and run["id"] in {row[0] for row in queued}


def test_a_dns_failure_opens_an_outage_only_once_a_second_machine_fails_to_reach_the_host(client, hub, hub_db):  # noqa: F811
    first, second = (add_worker(client, hub["owner"], name, slots=2) for name in ("mini-a", "mini-b"))
    on_machine(hub_db, first, "m-" + "a" * 16)
    on_machine(hub_db, second, "m-" + "b" * 16)
    dispatched_parts(client, hub["owner"], [1, 2, 3])

    one = claim(client, first)["id"]
    failed(client, first, one, DNS)
    assert outages(hub_db) == []  # one machine: maybe its own network
    r = tables.runs
    assert len(sql(hub_db, select(r.c.id).where(r.c.parent_run_id == one, r.c.state == "queued"))) == 1
    assert sql(hub_db, select(r.c.state, r.c.failure_cause).where(r.c.id == one)) == [("lost", "remote_unavailable")]

    again = claim(client, first)["id"]  # no outage: the runs of the host are claimed as before
    failed(client, first, again, DNS, cause="remote_unavailable")
    assert outages(hub_db) == []  # the same machine again

    other = claim(client, second)["id"]
    failed(client, second, other, DNS)
    ((_, host, kind, ended_at, _),) = outages(hub_db)
    assert (host, kind, ended_at) == (HOST, "dns", None)
    assert claim(client, second) is None


def test_a_run_the_hub_does_not_retry_fails_with_no_triage_while_the_outage_opens(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mini")
    (run_id,) = dispatched_parts(client, hub["owner"], [1])
    r = tables.runs
    sql(hub_db, update(r).values(max_attempts=1).where(r.c.id == run_id))
    assert claim(client, worker)["id"] == run_id
    failed(client, worker, run_id, TLS)
    assert sql(hub_db, select(r.c.state, r.c.failure_cause).where(r.c.id == run_id)) == [
        ("failed", "remote_unavailable")
    ]
    assert len(outages(hub_db)) == 1
    assert count(hub_db, tables.run_triage) == 0
