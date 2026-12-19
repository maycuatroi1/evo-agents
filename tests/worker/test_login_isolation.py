from __future__ import annotations

import asyncio
import os
import stat

from evo_agents.worker import health
from tests.worker.fake_hub import FakeHub
from tests.worker.test_plan_runs import PROJECT, daemon_on, machine  # noqa: F401 (machine, a fixture)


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
