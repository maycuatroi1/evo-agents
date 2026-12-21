from __future__ import annotations

import asyncio
import os
import stat

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.worker import health
from tests.worker.fake_hub import FakeHub
from tests.worker.test_plan_runs import PROJECT, daemon_on, machine  # noqa: F401 (machine, a fixture)

RUNTIMES = ("claude-code", "codex", "opencode")


def test_daemon_look_runs_no_login_status_program(machine, tmp_path, monkeypatch):
    counter = tmp_path / "calls"
    bin_dir = tmp_path / "status-bin"
    bin_dir.mkdir()
    for binary in health.BINARIES.values():
        program = bin_dir / binary
        program.write_text(f'#!/bin/sh\necho x >> "{counter}"\nexit 0\n')
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
    path = os.pathsep.join([str(bin_dir), machine.env.get("PATH") or os.environ["PATH"]])
    machine.env["PATH"] = path
    monkeypatch.setenv("PATH", path)

    async def go():
        hub = FakeHub(PROJECT)
        url = await hub.start()
        try:
            async with daemon_on(machine, url) as daemon:
                await daemon.look_at_machine(force=True)
        finally:
            await hub.stop()

    asyncio.run(go())
    assert not counter.exists()


def look_with(machine, monkeypatch, *, labels, found, turns=()):
    monkeypatch.setattr(health, "logins", lambda names=(), *, path=None: dict(found))
    seen = {}

    async def go():
        hub = FakeHub(PROJECT)
        url = await hub.start()
        try:
            async with daemon_on(machine, url) as daemon:
                daemon.config.labels = labels
                daemon.leased.clear()
                for runtime, leased, authenticated in turns:
                    daemon.saw_agent(runtime, leased=leased, authenticated=authenticated)
                await daemon.look_at_machine(force=True)
                seen.update(daemon.health["logins"])
        finally:
            await hub.stop()

    asyncio.run(go())
    return seen


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize("state", ["missing", "unknown", "unauthorized"])
def test_a_pool_worker_with_no_history_keeps_each_login_at_its_machine_state(machine, monkeypatch, runtime, state):  # noqa: F811
    seen = look_with(machine, monkeypatch, labels=["pool=ci"], found={runtime: state})
    assert seen == {runtime: state}


def test_a_pool_worker_reads_leased_only_for_the_runtime_whose_lease_authenticated(machine, monkeypatch):  # noqa: F811
    found = {"claude-code": "unauthorized", "codex": "unauthorized", "opencode": "missing"}
    seen = look_with(machine, monkeypatch, labels=["pool=ci"], found=found, turns=[("codex", True, True)])
    assert seen == {"claude-code": "unauthorized", "codex": "leased", "opencode": "missing"}


def test_a_pool_worker_whose_lease_was_refused_and_a_worker_of_no_pool_still_read_unauthorized(machine, monkeypatch):  # noqa: F811
    found = {"claude-code": "unauthorized"}
    refused = look_with(machine, monkeypatch, labels=["pool=ci"], found=found, turns=[("claude-code", True, False)])
    assert refused == found
    assert look_with(machine, monkeypatch, labels=[], found=found) == found
