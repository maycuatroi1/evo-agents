from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from aiohttp import web

from evo_agents.worker import gitops
from evo_agents.worker.run import CommandRun
from evo_agents.worker.runner import context as context_module
from evo_agents.worker.runner import deadline, reports
from evo_agents.worker.spool import Spool, SpoolBudget, leftover_runs
from tests.worker.fake_hub import FakeHub
from tests.worker.test_plan_runs import (
    PROJECT,
    WAIT,
    daemon_on,
    machine,  # noqa: F401 (a fixture)
    plan_body,
    wait_for,
)

TIMEOUT_S = 2.0
GRACE_S = 6.0


class DownHub(FakeHub):
    def __init__(self, project: str):
        super().__init__(project)
        self.down = False
        self.reports_down = False
        self.refused_reports = 0

    @staticmethod
    def unavailable() -> web.Response:
        return web.json_response({"error": "unavailable", "message": "the hub is down"}, status=503)

    async def _state(self, request: web.Request) -> web.Response:
        if self.down or self.reports_down:
            self.refused_reports += 1
            return self.unavailable()
        return await super()._state(request)

    async def _events(self, request: web.Request) -> web.Response:
        return self.unavailable() if self.down else await super()._events(request)

    async def _heartbeat(self, request: web.Request) -> web.Response:
        return self.unavailable() if self.down else await super()._heartbeat(request)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(deadline, "LOCAL_GRACE_S", GRACE_S)
    monkeypatch.setattr(deadline, "ENDING_BUDGET_S", 3.0)
    monkeypatch.setattr(deadline, "CHECK_S", 0.1)
    monkeypatch.setattr(deadline, "BODY_STOP_WAIT_S", 1.0)
    monkeypatch.setattr(deadline, "EVENTS_WAIT_S", 0.5)
    monkeypatch.setattr(deadline, "END_WAIT_S", 2.0)


def hang_after_the_turn(monkeypatch, hub: DownHub, *, everything: bool) -> dict:
    clock: dict = {}

    async def turn_then_hang(self, command, cwd):
        run = self.run
        await run.reports.report("running", only_from=("leased",))
        run.agent_starts()
        run.timeout_s = int(TIMEOUT_S)
        run.deadline = run.loop.time() + TIMEOUT_S
        clock.update(start=run.loop.time(), run=run)
        run.event("output", {"stream": "stdout", "line": "started"})
        if everything:
            hub.down = True
        else:
            hub.reports_down = True
        return 0

    monkeypatch.setattr(CommandRun, "execute", turn_then_hang)
    return clock


def go(machine, body) -> None:  # noqa: F811
    async def run() -> None:
        hub = DownHub(PROJECT)
        hub.put_plan(plan_body())
        url = await hub.start()
        try:
            async with daemon_on(machine, url) as daemon:
                await body(hub, daemon)
        finally:
            await hub.stop()

    asyncio.run(run())


def end_file(machine, run_id: int):  # noqa: F811
    return machine.home.spool_dir / f"{run_id}.end"


@pytest.mark.parametrize("everything", [False, True], ids=["hub_hears_heartbeats", "hub_unreachable"])
def test_a_run_hung_after_its_turn_ends_failed_timeout_here_and_its_end_reaches_the_hub_once_it_answers(
    machine,  # noqa: F811
    monkeypatch,
    quick,
    everything,
):
    async def body(hub: DownHub, daemon) -> None:
        clock = hang_after_the_turn(monkeypatch, hub, everything=everything)
        run_id = hub.queue_command_run("echo started")
        await wait_for(lambda: hub.refused_reports > 0, "the hub refusing the run's reports")
        assert hub.runs[run_id]["state"] == "running"
        await wait_for(lambda: end_file(machine, run_id).exists(), "the run's end kept in the spool")
        loop = asyncio.get_running_loop()
        assert loop.time() - clock["start"] <= TIMEOUT_S + GRACE_S, "ended here by its timeout plus the grace"
        await wait_for(lambda: run_id not in daemon.runs, "the run let go of by the daemon", timeout=GRACE_S + 30)
        kept = json.loads(end_file(machine, run_id).read_text(encoding="utf-8"))
        assert (kept["state"], kept["failure_cause"]) == ("failed", "timeout")
        assert kept["error"] == "it ran past its timeout of 0 minutes"
        assert machine.home.load_run(run_id)["state"] == "failed", "the worker's record says it ended"
        assert run_id in leftover_runs(machine.home.spool_dir)
        assert hub.runs[run_id]["state"] == "running", "the hub has not heard of it yet"
        hub.down = hub.reports_down = False
        assert await hub.wait_state(run_id, "failed", timeout=WAIT) == "failed"
        assert hub.runs[run_id]["failure_cause"] == "timeout"
        assert "started" in [e["body"].get("line") for e in hub.runs[run_id]["events"] if e["kind"] == "output"]
        await wait_for(lambda: not leftover_runs(machine.home.spool_dir), "the spool removed once the hub has it all")
        assert hub.moves(run_id)[-1] == "failed"

    go(machine, body)


def test_a_run_the_hub_let_go_of_that_hangs_is_let_go_of_here_with_no_report(machine, monkeypatch, quick):  # noqa: F811
    async def body(hub: DownHub, daemon) -> None:
        clock = hang_after_the_turn(monkeypatch, hub, everything=False)
        run_id = hub.queue_command_run("echo started")
        await wait_for(lambda: hub.refused_reports > 0, "the hub refusing the run's reports")
        hub.runs[run_id]["state"] = "failed"
        await wait_for(lambda: clock["run"].stop_reason == "gone", "the heartbeat's answer")
        await wait_for(lambda: run_id not in daemon.runs, "the run let go of by the daemon", timeout=GRACE_S + 30)
        assert asyncio.get_running_loop().time() - clock["start"] <= TIMEOUT_S + GRACE_S + 5
        assert not end_file(machine, run_id).exists(), "a run the hub let go of takes no report"
        assert hub.moves(run_id) == ["leased", "running"]

    go(machine, body)


def test_a_heartbeat_that_cancels_a_run_stops_its_verify_jobs_at_once(machine, monkeypatch):  # noqa: F811
    stopped: list[tuple[str, str]] = []
    real = context_module.verify_jobs.stop_all

    def record(directory):
        stopped.append((directory.parent.name, hub_of["hub"].runs[int(directory.parent.name)]["state"]))
        return real(directory)

    hub_of: dict = {}
    monkeypatch.setattr(context_module.verify_jobs, "stop_all", record)

    async def turn(self, command, cwd):
        run = self.run
        await run.reports.report("running", only_from=("leased",))
        run.agent_starts()
        for _ in range(400):
            run.check()
            await asyncio.sleep(0.05)
        return 0

    monkeypatch.setattr(CommandRun, "execute", turn)

    async def body(hub: DownHub, daemon) -> None:
        hub_of["hub"] = hub
        run_id = hub.queue_command_run("sleep 20")
        await hub.wait_state(run_id, "running", timeout=WAIT)
        hub.runs[run_id]["cancel"] = True
        assert await hub.wait_state(run_id, "cancelled", timeout=WAIT) == "cancelled"
        assert stopped and stopped[0] == (str(run_id), "running"), "stopped before the run's last report"

    go(machine, body)


def test_the_spool_keeps_the_end_of_a_run_until_the_hub_takes_it(tmp_path):
    spool = Spool(tmp_path, 41, SpoolBudget())
    assert spool.load_end() is None
    spool.save_end({"state": "failed", "failure_cause": "timeout", "error": "it ran past its timeout of 480 minutes"})
    assert leftover_runs(tmp_path) == [41], "a spool with an end and no event is left over too"
    again = Spool(tmp_path, 41, SpoolBudget())
    assert again.load_end() == {
        "state": "failed",
        "failure_cause": "timeout",
        "error": "it ran past its timeout of 480 minutes",
    }
    assert oct(spool.end_path.stat().st_mode & 0o777) == "0o600"
    spool.end_path.write_text("{cut by a crash", encoding="utf-8")
    assert again.load_end() is None
    again.save_end({"state": "failed"})
    again.clear_end()
    assert again.load_end() is None and leftover_runs(tmp_path) == []
    again.save_end({"state": "cancelled"})
    again.remove()
    assert leftover_runs(tmp_path) == []


def test_the_next_daemon_sends_the_end_a_previous_one_kept_after_its_events(machine):  # noqa: F811
    async def body(hub: DownHub, daemon) -> None:
        await wait_for(lambda: hub.runs[run_id]["state"] == "failed", "the end sent by the new daemon")
        assert [event["body"]["text"] for event in hub.runs[run_id]["events"]] == ["before the end"]
        assert hub.runs[run_id]["failure_cause"] == "timeout"
        await wait_for(lambda: not leftover_runs(machine.home.spool_dir), "the spool removed")

    async def run() -> None:
        nonlocal run_id
        hub = DownHub(PROJECT)
        hub.put_plan(plan_body())
        run_id = hub.queue_command_run("echo never")
        hub.queue.remove(run_id)
        hub.runs[run_id]["state"] = "verifying"
        spool = Spool(machine.home.spool_dir, run_id, SpoolBudget())
        spool.append("system", {"text": "before the end"})
        spool.save_end(
            {"state": "failed", "failure_cause": "timeout", "error": "it ran past its timeout of 30 minutes"}
        )
        url = await hub.start()
        try:
            async with daemon_on(machine, url) as daemon:
                await body(hub, daemon)
        finally:
            await hub.stop()

    run_id = 0
    machine.home.spool_dir.mkdir(parents=True, exist_ok=True)
    asyncio.run(run())


TLS_LINE = "fatal: unable to access 'https://git.northwind.test/lumen/api.git/': gnutls_handshake() failed"


def fail_the_fetch(monkeypatch) -> None:
    async def unreachable(checkout, env=None):
        raise gitops._failure("fetch --prune --quiet origin", 128, "", TLS_LINE)

    monkeypatch.setattr(gitops, "fetch", unreachable)


def test_a_run_whose_repo_fetch_fails_is_reported_failed_with_the_fetch_named_and_holds_no_lease(
    machine,  # noqa: F811
    monkeypatch,
):
    fail_the_fetch(monkeypatch)

    async def body(hub: DownHub, daemon) -> None:
        run_id = hub.queue_command_run("echo never", "alpha")
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "failed", hub.texts(run_id)
        assert "git fetch in" in hub.runs[run_id]["error"]
        assert hub.runs[run_id]["failure_cause"] == "remote_unavailable"
        assert hub.moves(run_id) == ["leased", "failed"]
        await wait_for(lambda: run_id not in daemon.runs, "the run let go of by the daemon")

    go(machine, body)


def test_a_preparation_failure_whose_report_the_hub_does_not_take_is_kept_and_the_run_let_go_of(
    machine,  # noqa: F811
    monkeypatch,
):
    fail_the_fetch(monkeypatch)
    monkeypatch.setattr(reports, "PREPARATION_END_WAIT_S", 1.0)

    async def body(hub: DownHub, daemon) -> None:
        hub.reports_down = True
        run_id = hub.queue_command_run("echo never", "alpha")
        await wait_for(lambda: end_file(machine, run_id).exists(), "the run's end kept in the spool")
        await wait_for(lambda: run_id not in daemon.runs, "the run let go of by the daemon")
        assert hub.runs[run_id]["state"] == "leased"
        hub.reports_down = False
        assert await hub.wait_state(run_id, "failed", timeout=WAIT) == "failed"
        assert hub.runs[run_id]["failure_cause"] == "remote_unavailable"
        assert hub.moves(run_id)[-1] == "failed"

    go(machine, body)
