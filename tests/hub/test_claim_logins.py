"""The logins a claim reads (plan runs-survive-bad-machines, criterion a1; docs/workers.md, Logins a claim reads): a
worker whose login of a runtime is unauthorized or missing takes no run that would run that runtime on the machine's
own login, still takes the runs the hub leases an account of it, and the reasons a queued run waits name the runtime
and its state, read through the same ``Claimer`` as the claim."""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import update  # noqa: E402

from evo_agents.hub.tables import core as tables  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_decisions import fit_of  # noqa: E402
from tests.hub.test_runs import PROJECT, RUNTIMES, add_worker, beat, claim, client, dispatched, hub  # noqa: E402, F401

DISK = {"free_gb": 120.0, "free_pct": 40.0}
BOTH = {**RUNTIMES, "codex": {"available": True, "version": "0.160.0"}}


def logins(client, worker: dict, **states: str) -> None:  # noqa: F811
    """The worker's heartbeat says each runtime's login is in ``states`` (claude_code for claude-code)."""
    beat(client, worker, health={"disk": DISK, "logins": {k.replace("_", "-"): v for k, v in states.items()}})


def pool_holds(db, env_var: str) -> None:
    """The account pool of the project's default agent holds an account of ``env_var`` alone."""
    s = tables.secrets
    sql(db, update(s).where(s.c.name == f"token-{PROJECT}").values(env_var=env_var))


def test_a_run_leased_an_account_goes_to_a_worker_whose_own_login_is_unauthorized(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    logins(client, worker, claude_code="unauthorized")
    run = dispatched(client, hub["owner"], [2], approval="auto")[0]
    spec = claim(client, worker)
    assert spec is not None and spec["id"] == run["id"], "the pool's claude-code account logs it in"


@pytest.mark.parametrize("state", ["unauthorized", "missing"])
def test_a_run_on_the_machines_own_login_waits_and_its_reason_names_runtime_and_state(
    client,  # noqa: F811
    hub,  # noqa: F811
    hub_db,
    state,
):
    worker = add_worker(client, hub["owner"], "mac-mini")
    pool_holds(hub_db, "OPENAI_API_KEY")  # an account of no runtime the worker runs
    logins(client, worker, claude_code=state)
    run = dispatched(client, hub["owner"], [2], approval="auto")[0]
    assert claim(client, worker) is None

    _, fit, reasons = fit_of(client, hub, run["id"], "mac-mini")
    assert fit is False
    assert any("claude-code" in reason and state in reason for reason in reasons), reasons

    logins(client, worker, claude_code="unknown")  # a daemon that cannot tell does not stop the queue
    assert claim(client, worker)["id"] == run["id"]


def test_a_run_asking_for_any_goes_to_the_runtime_whose_login_works(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini", runtimes=BOTH)
    pool_holds(hub_db, "OPENAI_API_KEY")
    logins(client, worker, claude_code="missing", codex="ok")
    run = dispatched(client, hub["owner"], [2], approval="auto")[0]
    spec = claim(client, worker)
    assert spec is not None and spec["id"] == run["id"]
    assert spec["runtime"] == "codex", "claude-code would run on a missing login"
