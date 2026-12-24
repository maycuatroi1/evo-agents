"""A run on this worker: what every kind of run shares (``Run``), and what a kind brings to it (``kind.RunKind``)."""

from __future__ import annotations

import asyncio
import contextlib
import functools
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub.curator import core as curator
from evo_agents.worker import verify_jobs
from evo_agents.worker.adapter import AgentEvent, Outcome
from evo_agents.worker.credentials import core as credentials
from evo_agents.worker.credentials.core import RunCredentials
from evo_agents.worker.runner import deadline
from evo_agents.worker.runner import keys as run_keys
from evo_agents.worker.runner import scope as run_scope
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.agent import Agent
from evo_agents.worker.runner.common import RunFailed, RunGone, Stopped, log, now
from evo_agents.worker.runner.inbox import Inbox
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.kinds import kind_class
from evo_agents.worker.runner.outputs import CLOSE_GRACE_SECONDS, Outputs
from evo_agents.worker.runner.reports import LOG_LIMIT_BYTES, Reports
from evo_agents.worker.runner.sender import Sender
from evo_agents.worker.runner.transitions import failure_ending, run_record, stop_ending
from evo_agents.worker.runner.watchdog import Watchdog
from evo_agents.worker.spool import Spool, encode_event

if TYPE_CHECKING:
    from evo_agents.worker.runner.host import RunHost

SENDER_GRACE_SECONDS = 30.0


def _own_keys(curator: dict | None) -> tuple[str | None, str | None, str | None, str | None]:
    if curator is None:
        return None, None, None, None
    kinds = ("judge", "replay", "history", "probe")
    return tuple(curator.pop(f"{kind}_key", None) for kind in kinds)  # type: ignore[return-value]


def _evolve_key(spec: dict, curator: dict | None) -> str | None:
    found = curator.pop("evolve_key", None) if curator is not None else None
    own = spec.pop("evolve_key", None)
    return found or own


def _curator_of(spec: dict) -> dict | None:
    found = spec.get("curator")
    return found if isinstance(found, dict) else None


class Run:
    def __init__(self, daemon: RunHost, spec: dict):
        self.daemon = daemon
        self.spec = spec
        self.id = int(spec["id"])
        self.project = spec["project"]
        self.repo = spec["repo"]
        self.branch = spec.get("branch")
        self.runtime = spec["runtime"]
        self.mode = spec.get("mode") or "headless"
        self.approval = spec.get("approval") or "review"
        self.timeout_s = int(spec.get("timeout_min") or 60) * 60
        self.title = ""
        self.state = "leased"
        self.ended = False
        self.end_pending = False
        self.send_deferred = False
        self.stop_reason: str | None = None
        self.stop_event = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.deadline = self.loop.time() + self.timeout_s
        self.agent_started = False
        self.waiting_since: float | None = None
        self.park_asked = asyncio.Event()
        self.parked = False
        self.inbox_arrived = asyncio.Event()
        self.finish_asked = asyncio.Event()
        self.open_decisions = 0
        self.worktree: Path | None = None
        self.venvs: dict[str, Path] = {}
        self.verify: list[dict] = []
        self.summary: str | None = None
        self.proofs: list[dict] | None = None
        self.outcome: Outcome | None = None
        self.curator: dict | None = _curator_of(spec)
        # the runs' own keys live in this object alone, out of the spec its adapter and records see
        self.judge_key, self.replay_key, self.history_key, self.probe_key, self.evolve_key = (
            *_own_keys(self.curator),
            _evolve_key(spec, self.curator),
        )
        self.listeners: list = []
        self.unsupported_noted: set[str] = set()
        self._background: set[asyncio.Task] = set()
        self.spool_failed = 0
        home = daemon.home
        home.run_dir(self.id).mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log_path, self.log_bytes = home.run_dir(self.id) / "events.jsonl", 0
        self.spool = Spool(home.spool_dir, self.id, daemon.budget)
        self.ssh_before = run_keys.Snapshot.taken(home.run_dir(self.id), run_keys.ssh_dir(daemon.env))
        self.sender = Sender(daemon, self.spool)
        self.watchdog = Watchdog(self, curator.budget_of(spec) or {})
        self.credentials = RunCredentials(
            self.id,
            home,
            daemon.env,
            self.note,
            guarded=self.curator is not None or run_kinds.of(spec.get("kind")).guarded,
        )
        self.agent = Agent(self)
        self.inbox, self.reports = Inbox(self), Reports(self)
        self.record = run_record(spec, now().isoformat(), self.curator)
        home.save_run(self.record)
        self.kind: RunKind = kind_class(spec)(self)

    def event(self, kind: str, body: dict, at: datetime | None = None) -> None:
        at = at or now()
        self.watchdog.saw(kind, body)
        for listen in self.listeners:
            listen(kind, body)
        body = credentials.redact(body)
        try:
            seq = self.spool.append(kind, body, at)
        except OSError as exc:
            seq = None
            if not self.spool_failed:
                log.error("an event of the run could not be spooled", extra={"run_id": self.id, "error": str(exc)})
            self.spool_failed += 1
        if seq is not None:
            self.sender.poke()
        if self.log_bytes < LOG_LIMIT_BYTES:
            line = encode_event(seq or 0, kind, body, at)
            with contextlib.suppress(OSError), open(self.log_path, "ab") as handle:
                handle.write(line)
            self.log_bytes += len(line)

    def agent_event(self, event: AgentEvent) -> None:
        self.event(event.kind, self.outputs.take(event), event.at)

    @functools.cached_property
    def outputs(self) -> Outputs:
        return Outputs(self)

    def note(self, text: str, **extra) -> None:
        self.event("system", {"text": text, **extra})

    def request_stop(self, reason: str) -> None:
        if self.stop_reason is None:
            self.stop_reason = reason
            log.info("run asked to stop", extra={"run_id": self.id, "reason": reason})
            if reason in deadline.STOP_REASONS:
                self.spawn(self._stop_verify_jobs())
        self.stop_event.set()

    async def _stop_verify_jobs(self) -> None:
        with contextlib.suppress(OSError):
            await asyncio.to_thread(verify_jobs.stop_all, self.daemon.home.run_dir(self.id) / verify_jobs.JOBS_DIR)

    def check(self) -> None:
        if self.stop_reason is not None:
            raise Stopped(self.stop_reason)
        if self.loop.time() > self.deadline:
            self.stop_reason = "timeout"
            raise Stopped("timeout")

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    def unsupported(self, what: str, why: str) -> None:
        if what in self.unsupported_noted:
            return
        self.unsupported_noted.add(what)
        self.note(f"The owner asked for a {what}; this worker cannot do it ({why}), so the run goes on.")

    def request_takeover(self) -> None:
        self.agent.request_takeover()

    def request_handback(self) -> None:
        self.agent.request_handback()

    def open_terminal(self) -> None:
        self.agent.terminal.open_web()

    def inbox_waits(self) -> None:
        self.inbox_arrived.set()
        self.spawn(self.inbox.deliver())

    def renew_credentials(self) -> None:
        self.note("The hub lost the run while this worker was silent and gave it back; its leases are taken again.")
        self.spawn(self.credentials.renew())

    def request_park(self) -> None:
        if not self.kind.parks:
            self.request_stop("gone")
            return
        if self.ended or self.park_asked.is_set():
            return
        agent = self.agent
        log.info("park asked", extra={"run_id": self.id, "phase": agent.phase})
        self.park_asked.set()
        if agent.running and agent.adapter is not None:
            self.note("The hub parked the run: the agent stops at the end of its turn.")
            self.spawn(agent.stop_at_boundary(agent.adapter))
        if agent.phase == "interactive":
            agent.handback_asked.set()

    def park_requested(self) -> bool:
        return self.kind.parks and self.park_asked.is_set()

    def request_finish(self) -> None:
        if self.ended or self.finish_asked.is_set():
            return
        log.info("finish asked", extra={"run_id": self.id, "phase": self.agent.phase})
        self.finish_asked.set()
        if self.kind.chat:
            self.note("The owner ended the chat: the run ends done once the agent's turn is over.")
        else:
            self.note(
                "The owner chose an option of a decision that ends the run: it ends done once the agent's turn that "
                "takes the answer is over, the steps of its plan left as they are."
            )

    async def watch(self) -> str | None:
        return await self.watchdog.watch(self.kind.watched())

    def agent_starts(self) -> None:
        if not self.agent_started:
            self.agent_started = True
            self.deadline = self.loop.time() + self.timeout_s

    def agent_seconds(self) -> float:
        if not self.agent_started:
            return 0.0
        clock = self.waiting_since if self.waiting_since is not None else self.loop.time()
        return max(self.timeout_s - max(self.deadline - clock, 0.0), 0.0)

    async def main(self) -> None:
        sender = asyncio.create_task(self.sender.run())
        self.outputs.start()
        try:
            await deadline.bounded(self, self._work)
        finally:
            await self._wind_down(sender)

    async def _work(self) -> None:
        try:
            await self._go()
            if self.ended:
                await self.reports.upload(await self.kind.diff())
        except RunGone as exc:
            log.warning(
                "run left: the hub no longer takes it from this worker", extra={"run_id": self.id, "error": str(exc)}
            )
            await self.agent.interrupt()
        except Exception:
            log.exception("the worker failed while running", extra={"run_id": self.id})
            await self.agent.interrupt()
            with contextlib.suppress(RunGone):
                error = f"the worker on {self.daemon.config.name} failed while running"
                await self.reports.end("failed", error=error, failure_cause="worker_stopped")

    async def _go(self) -> None:
        try:
            await self.kind.steps()
        except RunFailed as exc:
            ending = failure_ending(exc)
            self.note(ending.note, **ending.extra)
            await self.reports.end(ending.state, **ending.fields)
        except Stopped as exc:
            await self._stopped(exc.reason)

    async def _stopped(self, reason: str) -> None:
        await self.agent.interrupt()
        ending = stop_ending(
            reason,
            timeout_s=self.timeout_s,
            state=self.state,
            worker=self.daemon.config.name,
            watchdog=self.watchdog.reason,
            verify=self.verify,
        )
        if ending is not None:
            self.note(ending.note, **ending.extra)
            await self.reports.end(ending.state, **ending.fields)

    async def _wind_down(self, sender: asyncio.Task) -> None:
        for task in list(self._background):
            task.cancel()
        await self._part("the run's web terminal was not closed", self.agent.terminal.close_web)
        await self._part("the run's browser was not closed", self.agent.close_browser)
        await self._part(
            "the run's outputs were not closed",
            functools.partial(self.outputs.close, 0 if self.daemon.hard_stop.is_set() else CLOSE_GRACE_SECONDS),
        )
        await self._part("the run's ssh keys were not moved out of ~/.ssh", self._move_keys)
        await self._part("the run's scope was not stopped", self._stop_scope)
        tries = {"tries": 1} if self.end_pending else {}
        await self._part(
            "the run's leases were not given back",
            functools.partial(self.credentials.release, stop=self.daemon.hard_stop, **tries),
        )
        self.sender.close()
        if not self.daemon.hard_stop.is_set() and not self.end_pending:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(sender), SENDER_GRACE_SECONDS)
        if not sender.done():
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender
        if self.end_pending:
            if not self.send_deferred and not self.sender.kept:
                deadline.deliver_later(self.daemon, self.spool)
        elif self.sender.settled:
            with contextlib.suppress(OSError):
                self.spool.remove()
        with contextlib.suppress(OSError):
            await asyncio.to_thread(verify_jobs.stop_all, self.daemon.home.run_dir(self.id) / verify_jobs.JOBS_DIR)
        # removed before the run counts as ended: a daemon dying in between leaves an abandoned run, not an orphan
        with contextlib.suppress(OSError):
            self.daemon.home.remove_agent(self.id)
        self.record["finished_at"] = now().isoformat()
        self.record["state"] = self.state
        with contextlib.suppress(OSError):
            self.daemon.home.save_run(self.record)
        await self._part("the run's branches were not let go", self.kind.release_branch)

    async def _stop_scope(self) -> None:
        if not self.parked:
            await run_scope.stop(self.id, self.daemon.env)

    async def _move_keys(self) -> None:
        env = self.daemon.env
        moved = await asyncio.to_thread(
            run_keys.move_keys, self.ssh_before, run_keys.ssh_dir(env), run_keys.keys_root(env), self.id
        )
        if not moved:
            return
        keys = [str(item.source) for item in moved if not item.source.name.endswith(".pub")]
        where = str(moved[0].target.parent)
        self.note(
            f"run {self.id} left {len(keys)} private key(s) under ~/.ssh ({', '.join(keys)}); the worker moved them to "
            f"{where}, so ssh and the doctor of every worker of the machine no longer find them there",
            ssh_keys_moved=keys,
            moved_to=where,
        )
        log.warning("moved the private keys a run left under ~/.ssh", extra={"run_id": self.id, "keys": keys})

    async def _part(self, failed: str, part) -> None:
        try:
            await part()
        except Exception:
            log.exception(failed, extra={"run_id": self.id})
