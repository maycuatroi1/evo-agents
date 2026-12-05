"""A run on this worker: what every kind of run shares (``Run``), and what a kind brings to it (``kind.RunKind``).

The daemon holds a ``Run`` for each run it claimed. The run's kind (``kinds.KINDS``: step, plan, review, judge, author,
chat, task, replay, history and the rest) is a ``RunKind`` the Run composes, never a subclass of the Run: it gets the Run in its constructor and works through the
parts the Run holds, which every kind shares: its log (``event``, ``note``) and the events on their way to the hub
(``sender``), its leases (``credentials``), its agent (``agent``), the owner's messages (``inbox``), its reports
(``reports``) and its budget (``watchdog``). The git, the preflight, the verify commands and the commit are functions of
the modules ``origin``, ``access``, ``verify`` and ``push``, which take the Run.

A hub that does not answer holds nothing up: events wait in the spool and each report is sent again with the backoff
until the hub answers, or says the run is no longer this worker's. A cancel, the run's timeout (counted from the
agent's start), or the hub no longer holding the run for this worker stop it (``Stopped``); a check that does not
pass fails it (``RunFailed``); both end it with a report (``transitions.stop_ending``, ``transitions.failure_ending``).
Once it is over here, its leases go back, its events are sent, and its worktrees leave the plan's branches.
"""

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
from evo_agents.worker.runner.outputs import CLOSE_GRACE, Outputs
from evo_agents.worker.runner.reports import LOG_LIMIT, Reports
from evo_agents.worker.runner.sender import Sender
from evo_agents.worker.runner.transitions import failure_ending, run_record, stop_ending
from evo_agents.worker.runner.watchdog import Watchdog
from evo_agents.worker.spool import Spool, encode_event

if TYPE_CHECKING:
    from evo_agents.worker.runner.host import RunHost

SENDER_GRACE = 30.0  # seconds the events left have to reach the hub once the run is over here


def _own_keys(curator: dict | None) -> tuple[str | None, str | None, str | None, str | None]:
    """The judge, replay, history and probe keys of a run of the Curator, taken out of its spec (None for another
    run)."""
    if curator is None:
        return None, None, None, None
    kinds = ("judge", "replay", "history", "probe")
    return tuple(curator.pop(f"{kind}_key", None) for kind in kinds)  # type: ignore[return-value]


def _evolve_key(spec: dict, curator: dict | None) -> str | None:
    """The key of an evolve run, taken out of its spec: its role's (``curator.evolve_key``), else the spec's own."""
    found = curator.pop("evolve_key", None) if curator is not None else None
    own = spec.pop("evolve_key", None)
    return found or own


def _curator_of(spec: dict) -> dict | None:
    found = spec.get("curator")
    return found if isinstance(found, dict) else None


class Run:
    """One run on this worker, from the claim to its last report: its state and log, what the heartbeat asks of it,
    the parts every kind shares, and its kind (``kind``)."""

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
        self.title = ""  # its kind names it
        self.state = "leased"
        self.ended = False
        self.end_pending = False  # ended here on its own deadline: the report that ends it waits in the spool
        self.stop_reason: str | None = None
        self.stop_event = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.deadline = self.loop.time() + self.timeout_s  # from the claim until the agent starts, then from there
        self.agent_started = False  # the agent (headless or in a terminal) has started once: the timeout counts
        self.waiting_since: float | None = None  # the run waits for its owner's answer: its agent time stands still
        self.park_asked = asyncio.Event()  # the hub parked a run of a kind that parks, or a new run resumes it
        self.parked = False
        self.inbox_arrived = asyncio.Event()  # the heartbeat counted messages of the owner in the inbox
        # the owner ended the chat of an author run, or chose an option of a decision that ends the run: end it done
        # after the turn
        self.finish_asked = asyncio.Event()
        self.open_decisions = 0  # the run's decisions still open, as the last heartbeat counted them
        self.worktree: Path | None = None  # the agent's directory
        self.venvs: dict[str, Path] = {}  # repo -> its worktree, whose .venv the worker made (runner.venv)
        self.verify: list[dict] = []
        self.summary: str | None = None
        self.proofs: list[dict] | None = None  # a run of one step's proof of each criterion its step names
        self.outcome: Outcome | None = None
        self.curator: dict | None = _curator_of(spec)  # a run of the Curator: its role
        # A judge run's, a replay run's, a history run's, a probe run's and an evolve run's own key: in this object
        # alone, out of the spec its adapter and records see.
        self.judge_key, self.replay_key, self.history_key, self.probe_key, self.evolve_key = (
            *_own_keys(self.curator),
            _evolve_key(spec, self.curator),
        )
        self.listeners: list = []  # what a kind counts of its agent's events: each called with (kind, body)
        self.unsupported_noted: set[str] = set()
        self._background: set[asyncio.Task] = set()
        self.spool_failed = 0  # events the spool could not write (OSError: a full disk)
        home = daemon.home
        home.run_dir(self.id).mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log_path, self.log_bytes = home.run_dir(self.id) / "events.jsonl", 0
        self.spool = Spool(home.spool_dir, self.id, daemon.budget)
        # what ~/.ssh holds as the run starts: a private key it adds goes out of the way when it is over (run_keys)
        self.ssh_before = run_keys.Snapshot.taken(home.run_dir(self.id), run_keys.ssh_dir(daemon.env))
        self.sender = Sender(daemon, self.spool)
        self.watchdog = Watchdog(self, curator.budget_of(spec) or {})
        # A run of the Curator, and a release run, whose agent never holds a push credential: only the daemon's own git
        # gets the run's leases (credentials.RunCredentials.guarded).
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

    # Events

    def event(self, kind: str, body: dict, at: datetime | None = None) -> None:
        """Spool an event of the run and write it to its log, redacted as a session's digest is (``credentials.redact``)."""
        at = at or now()
        self.watchdog.saw(kind, body)  # the session's running cost, for the watchdog of a run of the Curator
        for listen in self.listeners:
            listen(kind, body)
        body = credentials.redact(body)
        try:
            seq = self.spool.append(kind, body, at)
        except OSError as exc:  # a full disk: the event is lost, and the run, its reports and its teardown go on
            seq = None
            if not self.spool_failed:
                log.error("an event of the run could not be spooled", extra={"run_id": self.id, "error": str(exc)})
            self.spool_failed += 1
        if seq is not None:
            self.sender.poke()
        if self.log_bytes < LOG_LIMIT:
            line = encode_event(seq or 0, kind, body, at)
            with contextlib.suppress(OSError), open(self.log_path, "ab") as handle:
                handle.write(line)
            self.log_bytes += len(line)

    def agent_event(self, event: AgentEvent) -> None:
        """An event of the run's agent, headless or in a terminal: the files the adapter took out of it go to the
        run's outputs (``Outputs.take``), and its body, which links to them, to the run's log."""
        self.event(event.kind, self.outputs.take(event), event.at)

    @functools.cached_property
    def outputs(self) -> Outputs:
        """The run's outputs on their way to the hub (``runner.outputs``)."""
        return Outputs(self)

    def note(self, text: str, **extra) -> None:
        """A ``system`` event: what the daemon does with the run."""
        self.event("system", {"text": text, **extra})

    # Control from the heartbeat and the daemon

    def request_stop(self, reason: str) -> None:
        if self.stop_reason is None:
            self.stop_reason = reason
            log.info("run asked to stop", extra={"run_id": self.id, "reason": reason})
            if reason in deadline.STOP_REASONS:  # the hub let go of it or cancelled it: its `worker step` verify too
                self.spawn(self._stop_verify_jobs())
        self.stop_event.set()

    async def _stop_verify_jobs(self) -> None:
        with contextlib.suppress(OSError):
            await asyncio.to_thread(verify_jobs.stop_all, self.daemon.home.run_dir(self.id) / verify_jobs.JOBS_DIR)

    def check(self) -> None:
        """Stopped when the run was asked to stop or ran out of time."""
        if self.stop_reason is not None:
            raise Stopped(self.stop_reason)
        if self.loop.time() > self.deadline:
            self.stop_reason = "timeout"
            raise Stopped("timeout")

    def spawn(self, coro) -> asyncio.Task:
        """Run ``coro`` next to the run, cancelled once the run is over here; its task."""
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    def unsupported(self, what: str, why: str) -> None:
        """The owner asked for something this worker cannot do: say so once in the run's log."""
        if what in self.unsupported_noted:
            return
        self.unsupported_noted.add(what)
        self.note(f"The owner asked for a {what}; this worker cannot do it ({why}), so the run goes on.")

    def request_takeover(self) -> None:
        """The heartbeat says the owner asked to drive the agent in a terminal (``Agent.request_takeover``)."""
        self.agent.request_takeover()

    def request_handback(self) -> None:
        """The heartbeat says the owner asked to let the agent go on headless (``Agent.request_handback``)."""
        self.agent.request_handback()

    def open_terminal(self) -> None:
        """The heartbeat says a browser waits for the run's terminal (``Terminal.open_web``)."""
        self.agent.terminal.open_web()

    def inbox_waits(self) -> None:
        """The heartbeat counts messages of the owner in the inbox: hand them to the agent, and wake a run that waits
        for its owner's answer."""
        self.inbox_arrived.set()
        self.spawn(self.inbox.deliver())

    def renew_credentials(self) -> None:
        """The heartbeat says the hub lost the run while this worker was silent and gave it back: the leases the loss
        ended, the GitHub tokens among them revoked, are taken again (``RunCredentials.renew``)."""
        self.note("The hub lost the run while this worker was silent and gave it back; its leases are taken again.")
        self.spawn(self.credentials.renew())

    def request_park(self) -> None:
        """The heartbeat says the hub parked the run, or that a new run resumes it. A run of a kind that parks stops
        its agent at the end of its turn, and keeps its session and worktrees; another run is no longer this
        worker's."""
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
        """The heartbeat says the owner ended the chat of an author run, or, for a run of another kind, answered a
        decision of the run with an option that ends it (``ends_run``): it ends done once the agent's turn is over,
        which for a run without a chat takes the answer first (``Conversation.wait_for_answer``), never sent back to
        the steps of its plan (``Conversation.keep_going``)."""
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
        """For a run of the Curator, after a heartbeat: the watchdog (``Watchdog.watch``) over its worktrees."""
        return await self.watchdog.watch(self.kind.watched())

    # Time

    def agent_starts(self) -> None:
        """The run's timeout counts from the first start of its agent."""
        if not self.agent_started:
            self.agent_started = True
            self.deadline = self.loop.time() + self.timeout_s

    def agent_seconds(self) -> float:
        """The agent time the run has used, as its timeout counts it: none before its agent first started, and none
        while it waits for its owner's answer, whose time moves the deadline back once the wait is over."""
        if not self.agent_started:
            return 0.0
        clock = self.waiting_since if self.waiting_since is not None else self.loop.time()
        return max(self.timeout_s - max(self.deadline - clock, 0.0), 0.0)

    # The run

    async def main(self) -> None:
        sender = asyncio.create_task(self.sender.run())
        self.outputs.start()
        try:
            await deadline.bounded(self, self._work)
        finally:
            await self._wind_down(sender)

    async def _work(self) -> None:
        """The run's steps, its last report and its uploads; bounded by its local deadline (``deadline.bounded``)."""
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
        """The run is over here: it ended, was parked, or the daemon stops. Its leases go back, its events go to the
        hub, and its worktrees leave the plan's branches. Each part is done whatever the one before it raised (a full
        disk raises OSError in many of them): the leases go back, finished_at is written and the branches are let go."""
        for task in list(self._background):
            task.cancel()
        await self._part("the run's web terminal was not closed", self.agent.terminal.close_web)
        # its Chromium ends writing its profile, then goes with runs/<run>/browser
        await self._part("the run's browser was not closed", self.agent.close_browser)
        await self._part(  # its text redacted with the leases
            "the run's outputs were not closed",
            functools.partial(self.outputs.close, 0 if self.daemon.hard_stop.is_set() else CLOSE_GRACE),
        )
        await self._part("the run's ssh keys were not moved out of ~/.ssh", self._move_keys)
        await self._part("the run's scope was not stopped", self._stop_scope)
        # A run ended on its local deadline tries the hub once: what it did not take goes with deliver_later.
        tries = {"tries": 1} if self.end_pending else {}
        await self._part(
            "the run's leases were not given back",
            functools.partial(self.credentials.release, stop=self.daemon.hard_stop, **tries),
        )
        self.sender.close()
        if not self.daemon.hard_stop.is_set() and not self.end_pending:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(sender), SENDER_GRACE)
        if not sender.done():
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender
        if self.end_pending:
            deadline.deliver_later(self.daemon, self.spool)
        elif self.sender.settled:
            with contextlib.suppress(OSError):
                self.spool.remove()
        # A verify job of `worker step` that still runs goes with the run (verify_jobs).
        with contextlib.suppress(OSError):
            await asyncio.to_thread(verify_jobs.stop_all, self.daemon.home.run_dir(self.id) / verify_jobs.JOBS_DIR)
        # The agent is over: before the run counts as ended here, so a daemon that dies in between leaves an
        # abandoned run rather than an orphan whose worktree the next one would remove.
        with contextlib.suppress(OSError):
            self.daemon.home.remove_agent(self.id)
        self.record["finished_at"] = now().isoformat()
        self.record["state"] = self.state
        with contextlib.suppress(OSError):
            self.daemon.home.save_run(self.record)
        await self._part("the run's branches were not let go", self.kind.release_branch)

    async def _stop_scope(self) -> None:
        """Stop the scopes of the run's agent (``run_scope``), and every process in them, unless the run is parked:
        the background jobs a parked run waits for go on in its scope until a run resumes it."""
        if not self.parked:
            await run_scope.stop(self.id, self.daemon.env)

    async def _move_keys(self) -> None:
        """Move the private keys the run left under ~/.ssh to ~/.evo/keys-of-runs/run-<id> (``run_keys``), and say so
        in its log, naming the run and the paths, never what a key holds."""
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
        """Await ``part()`` of the teardown; what it raises is logged as ``failed`` and the teardown goes on."""
        try:
            await part()
        except Exception:
            log.exception(failed, extra={"run_id": self.id})
