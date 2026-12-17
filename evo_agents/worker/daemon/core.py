"""``evo-agents worker run``: the daemon in the foreground."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from evo_agents import __version__
from evo_agents.guard_check import ENV as GUARD_ENV
from evo_agents.hub.runs import core as runs
from evo_agents.plugins.runtimes import AcpRuntime
from evo_agents.worker import checkouts, health, memory_room, skill_sync_loop
from evo_agents.worker.adapter import Adapter, detect_adapters, detect_runtimes
from evo_agents.worker.background import spawn
from evo_agents.worker.browser import session as browser_session
from evo_agents.worker.daemon.browser import BrowserInstall
from evo_agents.worker.daemon.claims import Claims
from evo_agents.worker.daemon.cleanup import Cleanup
from evo_agents.worker.daemon.heartbeat import Heartbeat, heartbeat_seconds
from evo_agents.worker.daemon.kg import Graphs
from evo_agents.worker.daemon.leftovers import Leftovers
from evo_agents.worker.daemon.networks import NetworkProbes
from evo_agents.worker.daemon.probes import RemoteProbes
from evo_agents.worker.daemon.state import WorkerState
from evo_agents.worker.daemon.updates import Updates
from evo_agents.worker.doctor import report as doctor_report
from evo_agents.worker.guards import policy as guard
from evo_agents.worker.home import WorkerConfig, WorkerHome, revoked_exit
from evo_agents.worker.hubapi import HubProblem, Outdated, WorkerHub, new_session
from evo_agents.worker.interactive import core as interactive
from evo_agents.worker.power import KeepAwake, WakeWatch
from evo_agents.worker.run import Run
from evo_agents.worker.selfupdate.updater import SelfUpdate
from evo_agents.worker.spool import SpoolBudget

log = logging.getLogger("evo_agents.worker")

EXIT_FAILED = 1
RUNTIMES_EVERY = 300.0
CHECKOUTS_EVERY_SECONDS = 60.0
LEFTOVER_GRACE_SECONDS = 30.0


class Daemon:
    def __init__(
        self,
        home: WorkerHome,
        config: WorkerConfig,
        token: str,
        *,
        adapters: Mapping[str, type[Adapter]],
        env: Mapping[str, str] | None = None,
        keep_awake: KeepAwake | None = None,
        wake: WakeWatch | None = None,
        self_update: SelfUpdate | None = None,
    ):
        self.home = home
        self.config = config
        self.token = token
        self.adapters = dict(adapters)
        self.env = dict(os.environ if env is None else env)
        self.env[GUARD_ENV] = str(guard.policy_path(home.root))
        self.heartbeat_s = heartbeat_seconds(self.env)
        self.budget = SpoolBudget()
        self.runs: dict[int, Run] = {}
        self.run_tasks: dict[int, asyncio.Task] = {}
        self.orphans: dict[int, dict] = {}
        self.runtimes: dict[str, dict] = {}
        self.logins: dict[str, str] = {}
        self.leased = health.load_leased(home.root)
        self.machine: str | None = None
        self.health: dict | None = None
        self.engine_usage: dict | None = None
        self._engine_look: asyncio.Task | None = None
        self.plugin_runtimes: dict[str, AcpRuntime] = {}
        self.plugin_adapters: dict[str, type[Adapter]] = {}
        self.checkouts: dict[str, dict] = {}
        self._set_up: dict[str, dict] = {}
        self.draining = False
        self.exit_code = 0
        self.stopped_by_hub = False
        self.hub: WorkerHub | None = None
        self.tmux = interactive.Tmux.from_env(self.env)
        self._repo_locks: dict[str, asyncio.Lock] = {}
        self._runtimes_at = float("-inf")
        self._checkouts_at = float("-inf")
        self.keep_awake = keep_awake or KeepAwake(config.name)
        self.wake = wake or WakeWatch()
        self.updater = self_update or SelfUpdate.here(home, self.env)
        self.outdated = False
        self.browsers: dict[int, browser_session.BrowserSession] = {}
        self._events()
        self.heartbeat = Heartbeat(self)
        self.state = WorkerState(self)
        self.claims = Claims(self)
        self.leftovers = Leftovers(self)
        self.cleaner = Cleanup(self)
        self.graphs = Graphs(self)
        self.browser = BrowserInstall(self)
        self.updates = Updates(self)
        self.remote_probes = RemoteProbes(self)
        self.network_probes = NetworkProbes(self)

    def _events(self) -> None:
        self.stopping = asyncio.Event()
        self.hard_stop = asyncio.Event()
        self.slot_free = asyncio.Event()
        self.beat_ok = asyncio.Event()
        self.doctor_due = asyncio.Event()

    def checkout_for(self, project: str, repo: str) -> Path | None:
        entry = self.checkouts.get(f"{project}/{repo}")
        return Path(entry["path"]) if entry else None

    def repo_lock(self, checkout: Path) -> asyncio.Lock:
        return self._repo_locks.setdefault(str(checkout), asyncio.Lock())

    def add_checkout(self, project: str, repo: str, path: Path) -> None:
        key = f"{project}/{repo}"
        self.checkouts[key] = self._set_up[key] = {"path": str(path), "branch": checkouts.git_branch(path)}
        self.config.checkouts = {**(self.config.checkouts or {}), key: str(path)}
        try:
            on_disk = self.home.load_config()
        except Exception:
            on_disk = self.config
        on_disk.checkouts = {**(on_disk.checkouts or {}), key: str(path)}
        try:
            self.home.save(on_disk)
        except OSError as exc:
            log.error("config.json could not be written; the checkout holds until the daemon stops", exc_info=exc)
        log.info("checkout set up", extra={"checkout": key, "path": str(path)})

    def fatal(self, problem: HubProblem) -> None:
        if not self.stopped_by_hub:
            self.stopped_by_hub = True
            outdated = self.outdated = isinstance(problem, Outdated)
            self.exit_code = EXIT_FAILED if outdated else revoked_exit(self.env)
            log.error(
                "the hub no longer speaks this daemon's protocol: it updates itself when it may, else upgrade evo-agents"
                if outdated
                else "the hub no longer takes this worker: it or its token was revoked; stopping",
                extra={"status": problem.status, "error": str(problem), "exit_code": self.exit_code},
            )
        for run in self.runs.values():
            run.request_stop("gone")
        self.stopping.set()
        self.hard_stop.set()

    async def look_at_machine(self, force: bool = False) -> None:
        now = asyncio.get_running_loop().time()
        if force or now - self._runtimes_at > RUNTIMES_EVERY:
            self.runtimes = await asyncio.to_thread(self._detect)
            found = await asyncio.to_thread(health.logins, path=self.env.get("PATH"))
            self.logins = health.steady(self.logins, found)
            await self.browser.look()
            if self._engine_look is None or self._engine_look.done():  # a slow engine never holds up a heartbeat
                self._engine_look = spawn(self._look_at_engine(), "engine-usage")
            self._runtimes_at = now
        if self.machine is None:
            self.machine = await asyncio.to_thread(health.machine_key)
        try:
            room = await asyncio.to_thread(memory_room.read_room)
        except Exception:
            room = None
        self.health = await asyncio.to_thread(
            health.report,
            self.home.worktrees_dir,
            health.with_leases(self.logins, self.leased),
            self.cleaner.reserve_gb,
            self.cleaner.reported_headroom_gb,
            self.engine_usage,
            room,
            self.claims.held_for_memory,
            self.claims.held_since,
        )
        if force or now - self._checkouts_at > CHECKOUTS_EVERY_SECONDS:
            found = await asyncio.to_thread(checkouts.discover, self.config)
            for key, entry in self._set_up.items():  # set up while the look ran, before config.json held it
                if key not in found and checkouts.is_work_tree(Path(entry["path"])):
                    found[key] = entry
            self.checkouts = found
            self._checkouts_at = now

    async def _look_at_engine(self) -> None:
        self.engine_usage = await asyncio.to_thread(self.cleaner.engine_usage)

    def saw_agent(self, runtime: str, *, leased: bool, authenticated: bool) -> None:
        self._keep_leased(runtime, leased and authenticated)

    def expect_lease(self, runtime: str) -> None:
        if runtime not in self.leased:
            self._keep_leased(runtime, True)

    def _keep_leased(self, runtime: str, found: bool) -> None:
        if self.leased.get(runtime) == found:
            return
        self.leased[runtime] = found
        try:
            health.save_leased(self.home.root, self.leased)
        except OSError:
            log.warning("the leased logins were not saved", extra={"runtime": runtime}, exc_info=True)

    def look_again(self, *, runtimes: bool = False, checkouts: bool = False) -> None:
        if runtimes:
            self._runtimes_at = float("-inf")
        if checkouts:
            self._checkouts_at = float("-inf")

    def _detect(self) -> dict[str, dict]:
        last = dict(self.runtimes)
        return {
            **detect_runtimes(self.adapters, previous=last),
            **detect_adapters(self.plugin_adapters, previous=last),
        }

    @property
    def free_slots(self) -> int:
        return max(0, self.config.slots - len(self.runs))

    def in_pool(self) -> bool:
        return skill_sync_loop.pool_of(self.config.labels or ()) is not None

    def says(self, feature: str) -> bool:
        if feature == runs.KG_SYNC:
            return self.graphs.on
        if feature == runs.SKILL_SYNC:
            return self.in_pool()
        return feature != runs.BROWSER or self.browser.report is not None

    async def run(self) -> int:
        self._events()
        self.graphs.wake = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self._signal, sig)
        session = new_session()
        self.hub = WorkerHub(self.config.url, self.token, session)
        background: list[asyncio.Task] = []
        try:
            await self.leftovers.clear()
            await self.look_at_machine(force=True)
            self._log_start()
            self.updater.publish(held=0, orphans=len(self.orphans), worker=self.updates.who())
            background = self._start_parts()
            await self.stopping.wait()
            await self._wind_down(*background[:3])
        finally:
            await self._close(background, session)
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.remove_signal_handler(sig)
        log.info("worker stopped", extra={"exit_code": self.exit_code})
        return self.exit_code

    def _start_parts(self) -> list[asyncio.Task]:
        assert self.hub is not None
        leftovers = spawn(self.leftovers.send_events(), "leftovers")
        heartbeat = spawn(self.heartbeat.loop(), "heartbeat")
        claims = spawn(self.claims.loop(), "claims")
        cleanup = spawn(self.cleaner.loop(), "cleanup")
        updates = spawn(self.updates.loop(), "self-update")
        doctoring = doctor_report.report_loop(
            self.hub,
            self.stopping,
            lambda: doctor_report.examine_here(self.env),
            secrets=(self.token,),
            due=self.doctor_due,
            watch=lambda: doctor_report.ssh_keys_here(self.env),
        )
        parts = [leftovers, claims, updates, heartbeat, cleanup, spawn(doctoring, "doctor-report")]
        if self.graphs.on:
            parts.append(spawn(self.graphs.loop(), "kg-sync"))
        if self.in_pool():
            syncing = skill_sync_loop.sync_loop(self.config.url, self.token, self.env, self.stopping)
            parts.append(spawn(syncing, "skill-sync"))
        return parts

    async def _wind_down(self, leftovers: asyncio.Task, claims: asyncio.Task, updates: asyncio.Task) -> None:
        claims.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await claims
        if self.run_tasks:
            log.info("waiting for the runs held to end", extra={"runs": sorted(self.run_tasks)})
        while self.run_tasks:
            await asyncio.wait(list(self.run_tasks.values()))
        if self.outdated:
            await self.updates.for_hub(updates)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(leftovers), 0 if self.hard_stop.is_set() else LEFTOVER_GRACE_SECONDS)

    async def _close(self, background: list[asyncio.Task], session) -> None:
        self.graphs.stop()
        if self.browser.installing is not None:
            background.append(self.browser.installing)
        for task in background:
            task.cancel()
        for task in background:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self.updater.settle()
        self.updater.close()
        await session.close()
        self.keep_awake.close()

    async def cleanup(self, now: datetime | None = None) -> list[int]:
        return await self.cleaner.sweep(now)

    def _log_start(self) -> None:
        available = sorted(name for name, report in self.runtimes.items() if report.get("available"))
        log.info(
            "worker started",
            extra={
                "hub": self.config.url,
                "worker_id": self.config.worker_id,
                "worker": self.config.name,
                "slots": self.config.slots,
                "runtimes": available,
                "checkouts": sorted(self.checkouts),
                "version": __version__,
                "commit": self.updater.install.commit,
                "self_update": self.updater.report(),
                "tmux": self.tmux.binary,
            },
        )
        if not self.tmux.available:
            log.warning("tmux is not on PATH: this worker takes headless runs only, with no takeover or terminal")
        if not available:
            log.warning("no runtime can take runs here; the worker claims nothing until one can")
        if not self.checkouts:
            log.info(
                "no checkout of the worker's projects found: each run clones the repos it needs",
                extra={"projects": self.config.projects},
            )

    def _signal(self, sig: int) -> None:
        name = signal.Signals(sig).name
        if not self.stopping.is_set():
            log.info(
                "stopping: no new claims; the runs held go on until they end or time out",
                extra={"signal": name, "runs": sorted(self.runs)},
            )
            self.stopping.set()
            return
        if not self.hard_stop.is_set():
            log.warning("stopping now: the agents are stopped and their runs fail", extra={"signal": name})
            self.hard_stop.set()
            for run in self.runs.values():
                run.request_stop("shutdown")
