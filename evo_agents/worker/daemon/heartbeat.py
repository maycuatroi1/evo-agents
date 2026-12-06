"""The heartbeat a worker's daemon sends to the hub, and the run controls its answer carries."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from evo_agents import __version__
from evo_agents.hub.runs import core as runs
from evo_agents.worker.hubapi import Backoff, Outdated, Refused, Unreachable
from evo_agents.worker.run import KINDS, Run

if TYPE_CHECKING:
    from evo_agents.worker.daemon.core import Daemon

log = logging.getLogger("evo_agents.worker")

HEARTBEAT_VARIABLE = "EVO_WORKER_HEARTBEAT_SECONDS"
MAX_HEARTBEAT_RUNS = 64
LOOK_WAIT = 5.0


def heartbeat_seconds(env: Mapping[str, str]) -> float:
    try:
        value = float(env.get(HEARTBEAT_VARIABLE) or runs.HEARTBEAT_SECONDS)
    except ValueError:
        value = float(runs.HEARTBEAT_SECONDS)
    return min(max(value, 0.2), float(runs.HEARTBEAT_SECONDS))


def take_control(run: Run, control: dict) -> None:
    if control.get("park"):
        run.request_park()
    elif not control.get("held"):
        run.request_stop("gone")
    elif control.get("cancel"):
        run.request_stop("cancel")
    else:
        decisions = control.get("decisions")
        run.open_decisions = decisions if isinstance(decisions, int) else 0
        requests = {
            "inbox": run.inbox_waits,
            "takeover": run.request_takeover,
            "handback": run.request_handback,
            "finish": run.request_finish,
            "terminal_open": run.open_terminal,
            "renew": run.renew_credentials,
        }
        for key, request in requests.items():
            if control.get(key):
                request()
        if run.curator is not None:
            run.spawn(run.watch())


class Heartbeat:
    def __init__(self, daemon: Daemon):
        self.daemon = daemon
        self.failures = 0
        self._looking: asyncio.Task | None = None

    async def loop(self) -> None:
        backoff = Backoff()
        while True:
            self.daemon.wake.turn("heartbeat")  # a sleep holds the claims, never the heartbeats of the runs held
            delay = self.daemon.heartbeat_s
            try:  # a bug here, the backoff's included, must not end the heartbeats, and with them the leases
                if await self.beat():
                    backoff.reset()
                else:
                    delay = min(delay, backoff.next())
            except Exception:
                log.exception("heartbeat failed")
            await asyncio.sleep(delay)

    def _held(self) -> list[int]:
        return sorted(run_id for run_id, run in self.daemon.runs.items() if not run.ended)

    async def beat(self) -> bool:
        daemon = self.daemon
        await self._look()
        held = self._held()[:MAX_HEARTBEAT_RUNS]
        asked = sorted(daemon.orphans)[: MAX_HEARTBEAT_RUNS - len(held)]
        answer = await self._send(held + asked, asked)
        if answer is None:
            return False
        listed = answer.get("runs") if isinstance(answer, dict) else None
        controls = [item for item in listed or [] if isinstance(item, dict)]
        if asked:  # before any claim, so a new run never starts next to an agent a dead daemon left
            await daemon.leftovers.settle_orphans(
                {item["id"]: item for item in controls if isinstance(item.get("id"), int) and item["id"] in asked}
            )
        daemon.beat_ok.set()
        if isinstance(answer, dict):
            daemon.state.take(answer)
        for control in controls:
            run_id = control.get("id")
            run = daemon.runs.get(run_id) if isinstance(run_id, int) else None
            if run is not None and not run.ended:
                take_control(run, control)
        return True

    async def _look(self) -> None:
        if self._looking is None or self._looking.done():
            self._looking = asyncio.create_task(self.daemon.look_at_machine())
        done, _ = await asyncio.wait({self._looking}, timeout=LOOK_WAIT)
        if not done:
            log.warning("looking at the machine takes long; the heartbeat goes with the last look")
        elif not self._looking.cancelled() and self._looking.exception() is not None:
            log.error("looking at the runtimes and checkouts failed", exc_info=self._looking.exception())

    async def _send(self, reported: list[int], orphans: list[int]):
        assert self.daemon.hub is not None
        try:
            answer = await self.daemon.hub.heartbeat(self.body(reported, orphans))
        except Unreachable as exc:
            self.failures += 1
            if self.failures <= 3 or self.failures % 20 == 0:
                log.warning("heartbeat not sent", extra={"failures": self.failures, "error": str(exc)})
            return None
        except Refused as exc:
            if isinstance(exc, Outdated) or exc.status in (401, 403):
                self.daemon.fatal(exc)
            else:
                log.error("heartbeat refused", extra={"status": exc.status, "error": str(exc)})
            return None
        if self.failures:
            log.info("heartbeat sent again", extra={"after_failures": self.failures})
            self.failures = 0
        return answer

    def body(self, reported: list[int], orphans: Sequence[int] = ()) -> dict:
        daemon = self.daemon
        body = {
            "runtimes": daemon.runtimes,
            "checkouts": daemon.checkouts,
            "free_slots": 0 if daemon.claims.held_for_memory else min(daemon.free_slots, runs.MAX_SLOTS),
            "runs": reported,
            "orphans": list(orphans),
            "agent_version": __version__,
            "run_kinds": [kind for kind in runs.RUN_KINDS if kind in KINDS],
            "features": [name for name in runs.WORKER_FEATURES if daemon.says(name)],
            **daemon.updater.heartbeat_fields(),
        }
        report = daemon.graphs.report()
        if report and report["projects"]:
            body["kg_sync"] = report
        found = getattr(daemon, "health", None)
        if found is not None:
            body["health"] = found
        machine = getattr(daemon, "machine", None)
        if machine:  # ``m-`` and 16 hex of a hash, never the machine's id
            body["machine"] = machine
        browser = daemon.browser
        if browser.report is not None:
            body["browser"] = browser.report
        if browser.asked is not None:
            body["browser_install"] = {key: value for key, value in browser.asked.items() if value is not None}
        probes = getattr(daemon, "remote_probes", None)
        probed = probes.report() if probes is not None else []
        if probed:
            body["remote_probes"] = probed
        networks = getattr(daemon, "network_probes", None)
        reached = networks.report() if networks is not None else []
        if reached:
            body["networks"] = reached
        return body
