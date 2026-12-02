"""evo_agents.infra.process: a process group signalled and stopped whole."""

import asyncio
import os
import signal
import subprocess
import sys

import pytest

from evo_agents.infra.process import ProcessGroup

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")


def started(script: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", script], start_new_session=True)


def reaped(process: subprocess.Popen, seconds: float) -> bool:
    try:
        process.wait(seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


def test_a_group_ends_on_sigterm_and_is_then_gone():
    process = started("import time; time.sleep(60)")
    group = ProcessGroup(process.pid)
    assert group.alive()
    assert group.stop(10.0, lambda seconds: reaped(process, seconds)) is True
    assert process.returncode == -signal.SIGTERM
    assert not group.alive() and group.signal(signal.SIGTERM) is False


def test_a_group_that_ignores_sigterm_is_killed_after_the_grace():
    process = started(
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(60)"
    )
    group = ProcessGroup(process.pid)
    asyncio.run(asyncio.sleep(0.3))  # the handler is in place
    assert group.stop(0.3, lambda seconds: reaped(process, seconds)) is False
    assert reaped(process, 10.0) and process.returncode == -signal.SIGKILL


def test_astop_awaits_the_wait_it_is_given():
    process = started("import time; time.sleep(60)")

    async def ended(seconds: float) -> bool:
        return await asyncio.to_thread(reaped, process, seconds)

    assert asyncio.run(ProcessGroup(process.pid).astop(10.0, ended)) is True


def test_a_group_of_no_process_is_not_signalled():
    assert ProcessGroup(2**22 + 12345).signal(0) is False
    assert os.getpgrp() and ProcessGroup(os.getpgrp()).alive()
