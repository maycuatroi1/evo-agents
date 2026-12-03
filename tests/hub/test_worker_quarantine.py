"""The quarantine of a worker that loses runs (plan runs-survive-bad-machines, criterion a2; docs/workers.md,
Quarantine): a worker that lost 2 runs within 60 minutes claims no new run for 30 minutes, a loss of the whole hub
counts for none, the owner hears of it once through machine_stopped, GET /v1/workers and ``worker list`` show it, and
no dispatch loses three attempts on one worker in a row."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy")  # macOS and Windows install no hub-server extra; the quarantine reads with it

from evo_agents.hub.server.workers.repository.quarantine import (
    QUARANTINE_SECONDS,
    QUARANTINE_WINDOW_SECONDS,
    Held,
    judge,
)
from evo_agents.worker.worker_lines import describe
from tests.hub import pg

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def lost(minutes_ago: float, held_for: float = 20) -> Held:
    end = NOW - timedelta(minutes=minutes_ago)
    return Held(end - timedelta(minutes=held_for), end, True)


def kept(minutes_ago: float = 0, held_for: float = 120) -> Held:
    """A run held from ``held_for`` minutes before ``minutes_ago`` to then, or still held at 0."""
    end = NOW - timedelta(minutes=minutes_ago)
    return Held(end - timedelta(minutes=held_for), None if minutes_ago == 0 else end, False)


def test_two_losses_within_the_window_quarantine_the_worker_from_the_last_of_them():
    found = judge({1: [lost(5), lost(25)], 2: [kept()]}, [1], NOW)
    assert found[1].until == NOW - timedelta(minutes=5) + timedelta(seconds=QUARANTINE_SECONDS)
    assert found[1].lost == 2


@pytest.mark.parametrize(
    "held",
    [
        [lost(5)],  # one loss
        [lost(5), lost(5 + QUARANTINE_WINDOW_SECONDS / 60 + 1)],  # two, further apart than the window
        [lost(QUARANTINE_SECONDS / 60 + 1), lost(QUARANTINE_SECONDS / 60 + 10)],  # its quarantine ended
    ],
)
def test_no_quarantine_for_one_loss_losses_far_apart_or_one_that_ended(held):
    assert judge({1: held, 2: [kept()]}, [1], NOW) == {}


def test_a_loss_of_the_whole_hub_counts_for_none():
    # Two workers of three that held runs lost runs together: the hub's deploy, not their machines.
    hub_wide = {1: [lost(5), lost(6)], 2: [lost(7), lost(8)], 3: [kept()]}
    assert judge(hub_wide, [1, 2], NOW) == {}
    # Two of four is not more than half: each machine lost its own.
    machines = {**hub_wide, 4: [kept()]}
    assert set(judge(machines, [1, 2], NOW)) == {1, 2}


def test_a_worker_alone_on_the_hub_is_still_quarantined():
    assert set(judge({1: [lost(5), lost(15)]}, [1], NOW)) == {1}


def test_worker_list_shows_the_quarantine_and_an_older_hub_shows_none():
    row = {"id": 7, "owner": "owner", "name": "mac-mini", "status": "online", "slots": 1, "held_runs": 0}
    until = "2026-12-03T12:25:00+00:00"
    assert "quarantined until " + until in describe({**row, "quarantined_until": until, "lost_runs": 2}, NOW)
    assert "quarantined" not in describe(row, NOW)


# The hub's side, on Postgres.

hub_only = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)

if pg.DSN:
    from sqlalchemy import func, select, update

    from evo_agents.hub.tables import core as tables
    from tests.hub import test_runs as h
    from tests.hub.live import sql
    from tests.hub.test_decisions import fit_of
    from tests.hub.test_machine_notices import notices, sweep
    from tests.hub.test_machines import FIRST
    from tests.hub.test_runs import client, hub  # noqa: F401 (fixtures)


def lose(client, db, worker: dict, run_id: int) -> None:  # noqa: F811
    """``worker`` claims run ``run_id``, runs it, and stops extending its lease; the reaper loses it."""
    assert h.claim(client, worker)["id"] == run_id
    h.moved(client, worker, run_id, "running")
    h.expire(db, run_id)
    assert sum(h.recover(client).values()) == 1


def next_of(db, run_id: int) -> int:
    ((found,),) = sql(db, select(tables.runs.c.id).where(tables.runs.c.parent_run_id == run_id))
    return found


def ended_long_ago(db, *run_ids: int) -> None:
    """The losses of ``run_ids`` as if they were three hours old: any quarantine they opened is over."""
    r = tables.runs
    sql(db, update(r).where(r.c.id.in_(run_ids)).values(finished_at=func.now() - timedelta(hours=3)))


@hub_only
def test_a_worker_that_lost_two_runs_claims_none_and_shows_and_tells_it(client, hub, hub_db):  # noqa: F811
    db = hub_db
    mac = h.add_worker(client, hub["owner"], "mac-mini")
    lab = h.add_worker(client, hub["owner"], "lab-02")
    h.beat(client, mac, machine=FIRST)
    first, second = (run["id"] for run in h.dispatched(client, hub["owner"], [4, 5], approval="auto"))
    lose(client, db, mac, first)
    lose(client, db, mac, second)

    h.steady(db, mac)  # steady, and still kept from new runs
    assert h.claim(client, mac) is None
    shown = client.get(f"/v1/workers/{mac['id']}", headers=hub["owner"]).json()
    assert shown["quarantined_until"] is not None and shown["lost_runs"] == 2
    until = datetime.fromisoformat(shown["quarantined_until"])
    assert timedelta(minutes=25) < until - datetime.now(UTC) <= timedelta(seconds=QUARANTINE_SECONDS)
    listed = {row["id"]: row for row in client.get("/v1/workers", headers=hub["owner"]).json()}
    assert listed[lab["id"]]["quarantined_until"] is None and listed[lab["id"]]["lost_runs"] == 0
    assert "quarantined until" in describe(listed[mac["id"]], datetime.now(UTC))

    retry = next_of(db, first)
    _, _, reasons = fit_of(client, hub, retry, "mac-mini")
    assert reasons != fit_of(client, hub, retry, "lab-02")[2], "the inbox says why it waits"
    assert h.claim(client, lab)["id"] == retry, "another worker takes the next attempt"

    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(db)
    assert details["state"] == "quarantined" and details["lost_runs"] == 2 and details["quarantined_until"]
    assert sweep(client)["sent"] == 0, "one notice a quarantine"


@hub_only
def test_no_worker_gets_a_third_attempt_of_a_run_it_lost_twice(client, hub, hub_db):  # noqa: F811
    db = hub_db
    mac = h.add_worker(client, hub["owner"], "mac-mini")
    first = h.dispatched(client, hub["owner"], [4], approval="auto")[0]["id"]
    lose(client, db, mac, first)
    second = next_of(db, first)
    h.steady(db, mac)
    lose(client, db, mac, second)
    third = next_of(db, second)
    ended_long_ago(db, first, second)  # out of quarantine, and steady
    h.steady(db, mac)
    assert h.claim(client, mac) is None
    lab = h.add_worker(client, hub["owner"], "lab-02")
    assert h.claim(client, lab)["id"] == third


@hub_only
def test_a_pinned_attempt_lost_twice_moves_to_another_ready_node(client, hub, hub_db):  # noqa: F811
    db = hub_db
    mac = h.add_worker(client, hub["owner"], "mac-mini")
    lab = h.add_worker(client, hub["owner"], "lab-02")  # a ready node of the same agent's pool
    first, second = h.lost_once(client, hub, db, mac, steps=(4,), pinned=True)
    assert h.of_run(db, second, "pinned_worker_id") == [(mac["id"],)], "one loss: it waits for mac-mini"
    h.steady(db, mac)
    lose(client, db, mac, second)
    third = next_of(db, second)
    assert h.of_run(db, third, "pinned_worker_id") == [(None,)]
    assert h.claim(client, lab)["id"] == third


@hub_only
def test_a_pinned_attempt_with_no_other_node_fails_when_its_worker_loses_it_twice(client, hub, hub_db):  # noqa: F811
    alone = h.add_worker(client, hub["owner"], "mac-mini")
    first, second = h.lost_once(client, hub, hub_db, alone, steps=(5,), pinned=True)
    h.steady(hub_db, alone)
    assert h.claim(client, alone)["id"] == second
    h.moved(client, alone, second, "running")
    h.expire(hub_db, second)
    assert h.recover(client)["failed"] == 1, "its session is on that machine alone: no third attempt there"
    assert h.of_run(hub_db, second, "state") == [("failed",)]
