"""The moves of a run reported to the hub, and its log and diff uploaded once it ended."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.hubapi import Backoff, HubProblem, Outdated, Refused, Unreachable
from evo_agents.worker.runner.common import (
    HARD_STOP_TRIES,
    ReportRefused,
    RunGone,
    asked_to_wait,
    log,
    pause_or_defer,
)
from evo_agents.worker.runner.sender import transient
from evo_agents.worker.runner.transitions import bare_report, end_fields, report_body

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

LOG_LIMIT_BYTES = 64 * 1024 * 1024
DIFF_LIMIT = gitops.DIFF_BYTES
PREPARATION_END_WAIT_S = 120.0


class Reports:
    def __init__(self, run: Run):
        self.run = run
        self.lock = asyncio.Lock()

    async def report(
        self,
        state: str,
        *,
        only_from: tuple[str, ...] | None = None,
        still: Callable[[], bool] | None = None,
        **fields,
    ) -> dict:
        run = self.run
        body = report_body(state, fields)
        async with self.lock:
            if only_from is not None and run.state not in only_from:
                return {}
            if still is not None and not still():
                return {}
            backoff = Backoff()
            stripped = False
            while True:
                try:
                    answer = await run.daemon.hub.report(run.id, body)
                except Unreachable as exc:
                    await self._resend_later(exc, state, backoff)
                    continue
                except Refused as exc:
                    if transient(exc):  # a proxy's 404 while the hub is redeployed: the run may well be ours still
                        await self._resend_later(exc, state, backoff)
                        continue
                    if isinstance(exc, Outdated) or exc.status in (401, 403):
                        run.daemon.fatal(exc)
                        raise RunGone(str(exc)) from None
                    if exc.status == 422 and not stripped and len(body) > 2:
                        # A field the hub does not take must not keep the run from ending: send the move alone.
                        log.error(
                            "report refused; sending it without its details",
                            extra={"run_id": run.id, "error": str(exc)},
                        )
                        body = bare_report(body)
                        stripped = True
                        continue
                    raise ReportRefused(f"the hub refused the report of {state}: {exc}", exc.status) from None
                run.state = state
                run.record["state"] = state
                with contextlib.suppress(OSError):
                    run.daemon.home.save_run(run.record)
                return answer if isinstance(answer, dict) else {}

    async def _resend_later(self, exc: HubProblem, state: str, backoff: Backoff) -> None:
        run = self.run
        asked = asked_to_wait(exc)
        if run.daemon.hard_stop.is_set() and (backoff.misses >= HARD_STOP_TRIES or asked):
            raise RunGone(f"the daemon stopped before the hub took the report of {state}") from None
        delay = backoff.delay_for(exc)
        log.warning(
            "report not sent; trying again",
            extra={"run_id": run.id, "state": state, "retry_in_s": round(delay, 1), "error": str(exc)},
        )
        if await pause_or_defer(run.daemon.hard_stop, delay, asked):
            raise RunGone(f"the daemon stopped before the hub took the report of {state}") from None

    async def report_running(self, only_from: tuple[str, ...]) -> None:
        agent = self.run.agent
        session_id = agent.adapter.session_id if agent.adapter is not None else None
        await self.report_session("running", only_from, session_id, still=lambda: agent.running)

    async def report_session(
        self, state: str, only_from: tuple[str, ...], session_id: str | None, still: Callable[[], bool] | None = None
    ) -> None:
        run = self.run
        try:
            fields = run.agent.model_fields()
            await self.report(state, only_from=only_from, still=still, session_id=session_id, **fields)
            run.agent.session_reported = session_id
        except RunGone as exc:
            log.warning("run is not this worker's any more", extra={"run_id": run.id, "error": str(exc)})
            run.request_stop("gone")

    async def end(self, state: str, **fields) -> None:
        run = self.run
        await run.agent.save_browser()
        await run.outputs.settle()
        adapter = run.agent.adapter
        fields = end_fields({**run.agent.model_fields(), **fields}, adapter.session_id if adapter is not None else None)
        if run.agent_started:
            await self._deliver_end(state, fields)
            return
        try:
            await asyncio.wait_for(self._deliver_end(state, fields), PREPARATION_END_WAIT_S)
        except TimeoutError:
            log.warning("the end of a run that failed in preparation did not reach the hub", extra={"run_id": run.id})
            self._keep_end(state, fields)

    async def _deliver_end(self, state: str, fields: dict) -> None:
        run = self.run
        if not await run.sender.drained():
            log.warning("ending the run with events unsent", extra={"run_id": run.id, "why": run.sender.gave_up})
        if run.sender.kept:
            self._keep_end(state, fields)
            return
        await self.report(state, **fields)
        run.ended = True
        log.info("run ended", extra={"run_id": run.id, "state": state, "error": fields.get("error")})

    def _keep_end(self, state: str, fields: dict) -> None:
        run = self.run
        try:
            run.spool.save_end(report_body(state, fields))
        except OSError:
            log.exception("the report that ends the run could not be kept", extra={"run_id": run.id})
        run.ended = True
        run.end_pending = True
        run.state = state
        run.record["state"] = state
        with contextlib.suppress(OSError):
            run.daemon.home.save_run(run.record)
        log.info("run ended here; its end waits behind unsent events", extra={"run_id": run.id, "state": state})

    async def upload(self, diff: bytes) -> None:
        run = self.run
        payloads: dict[str, bytes] = {}
        items = []
        with contextlib.suppress(OSError):
            if 0 < run.log_path.stat().st_size <= LOG_LIMIT_BYTES:
                payloads["run-log"] = run.log_path.read_bytes()
        if 0 < len(diff) <= DIFF_LIMIT:
            payloads["run-diff"] = diff
        if not payloads:
            return
        by_sha = {}
        for kind, data in payloads.items():
            sha = hashlib.sha256(data).hexdigest()
            by_sha[sha] = data
            items.append({"sha256": sha, "size": len(data), "kind": kind})
        try:
            answer = await run.daemon.hub.uploads(run.id, items)
            ids = []
            for ticket in answer.get("uploads") or []:
                await run.daemon.hub.put(ticket["url"], by_sha[ticket["sha256"]])
                ids.append(ticket["upload_id"])
            if ids:
                await run.daemon.hub.commit_blobs(run.id, ids)
            log.info("run log and diff uploaded", extra={"run_id": run.id, "kinds": sorted(payloads)})
        except (HubProblem, KeyError, TypeError) as exc:
            log.info("run log and diff not uploaded", extra={"run_id": run.id, "error": str(exc)})
