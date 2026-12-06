"""What the worker does differently on each operating system, one class per system (``of``)."""

from __future__ import annotations

import sys
import time
from collections.abc import Mapping
from pathlib import Path


class Platform:
    macos = False
    linux = False
    keychain = False
    needs_display = False
    locale = "C.UTF-8"
    browser_system = "linux"

    def __init__(self, name: str):
        self.name = name

    def manager(self, run=None, sleep=None, agent: str = ""):
        from evo_agents.worker.service import ServiceError

        raise ServiceError(
            f"evo-agents worker service needs launchd (macOS) or systemd (Linux), not {self.name}; run "
            "`evo-agents worker run` under a supervisor of your own instead"
        )

    def supervision(self, env: Mapping[str, str], ppid: int | None, cgroup: str | None, agents: Path | None, run):
        from evo_agents.worker.selfupdate.supervisor import Supervision

        return Supervision(None, reason=f"no service manager this daemon knows on {self.name}")

    def clock_through_sleep(self) -> int | None:
        return None

    def power(self):
        from evo_agents.worker.power import PowerUnavailable

        raise PowerUnavailable(f"the daemon makes power assertions on macOS only, not on {self.name}")

    def playwright_cache(self, env: Mapping[str, str]) -> Path:
        return Path(env.get("XDG_CACHE_HOME") or "~/.cache").expanduser() / "ms-playwright"


class MacOS(Platform):
    macos = True
    keychain = True
    locale = "en_US.UTF-8"
    browser_system = "darwin"

    def manager(self, run=None, sleep=None, agent: str = ""):
        from evo_agents.worker.service import Launchd

        return Launchd(run, sleep, agent)

    def supervision(self, env, ppid, cgroup, agents, run):
        import os

        from evo_agents.worker.selfupdate.supervisor import launchd

        return launchd(env, os.getppid() if ppid is None else ppid, agents)

    def clock_through_sleep(self) -> int | None:
        return getattr(time, "CLOCK_MONOTONIC", None)

    def power(self):
        from evo_agents.worker.power import MacPower

        return MacPower()

    def playwright_cache(self, env: Mapping[str, str]) -> Path:
        return Path("~/Library/Caches/ms-playwright").expanduser()


class Linux(Platform):
    linux = True
    needs_display = True

    def manager(self, run=None, sleep=None, agent: str = ""):
        from evo_agents.worker.service import Systemd

        return Systemd(run, sleep, agent)

    def supervision(self, env, ppid, cgroup, agents, run):
        import subprocess

        from evo_agents.worker.selfupdate.supervisor import read_cgroup, systemd

        return systemd(env, read_cgroup() if cgroup is None else cgroup, run or subprocess.run)

    def clock_through_sleep(self) -> int | None:
        return getattr(time, "CLOCK_BOOTTIME", None)


def of(name: str | None = None) -> Platform:
    name = sys.platform if name is None else name
    if name == "darwin":
        return MacOS(name)
    if name.startswith("linux"):
        return Linux(name)
    return Platform(name)
