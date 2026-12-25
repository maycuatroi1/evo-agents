"""The usage limit of the account a headless agent runs on, and the move to another account (``docs/credentials.md``,
section "Accounts").
"""

from __future__ import annotations

import asyncio
import re
from functools import partial
from typing import TYPE_CHECKING

from evo_agents.hub.accounts import MAX_FAILOVERS
from evo_agents.hub.runs import core as runs
from evo_agents.worker.adapter import AgentEvent, Outcome
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import log
from evo_agents.worker.runtimes.claude_code import OAUTH_TOKEN, unix_time

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

STATUSES = ("allowed", "allowed_warning", "rejected")
OVERAGE = ("allowed", "allowed_warning")  # an overageStatus with which a rejected limit lets the CLI go on
MAX_WINDOWS = 16
WINDOW = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
FAILOVER_PROMPT = (
    "The account this session ran on hit its usage limit, and the run goes on with another account. Go on with the "
    "task of the run from where the session and the working tree stand now, and finish it as the first message of "
    f"this session asks, writing {runs.RESULT_FILE} at the end."
)
AUTH_STATUS = "unauthorized"
AUTH_FAILOVER_PROMPT = FAILOVER_PROMPT.replace("hit its usage limit", "failed to authenticate")
LOG_IN_AGAIN = (
    "log in again: `evo-agents hub account login` renews an account of the hub, `claude` and /login a machine's own"
)
DISABLED_STATUS = "disabled"
DISABLED_FAILOVER_PROMPT = FAILOVER_PROMPT.replace("hit its usage limit", "had its Claude Code access disabled")
ASK_ADMIN = (
    "the account's Claude Code access is off (a payment or organization policy): ask the admin to re-enable it; the "
    "hub leaves the account out until its owner resumes it (`evo-agents hub account resume NAME`)"
)
WHAT = {"account_auth": "failed to authenticate", "account_disabled": "had its Claude Code access disabled"}
FAILOVER_PROMPTS = {"account_auth": AUTH_FAILOVER_PROMPT, "account_disabled": DISABLED_FAILOVER_PROMPT}


def _share(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        return None
    return float(value)


def _windows(found) -> dict:
    windows: dict[str, dict] = {}
    for name, window in (found if isinstance(found, dict) else {}).items():
        if len(windows) == MAX_WINDOWS or not isinstance(name, str) or not WINDOW.match(name):
            continue
        if isinstance(window, dict):
            item = {"utilization": _share(window.get("utilization")), "resets_at": unix_time(window.get("resetsAt"))}
            windows[name] = {key: value for key, value in item.items() if value is not None}
    return windows


def rate_limit_of(event: AgentEvent) -> dict | None:
    raw = event.raw
    if raw is None or raw.get("type") != "rate_limit_event":
        return None
    info = raw.get("rate_limit_info")
    info = info if isinstance(info, dict) else {}
    status = info.get("status")
    if status not in STATUSES:
        return None
    if status == "rejected" and (info.get("isUsingOverage") is True or info.get("overageStatus") in OVERAGE):
        status = "allowed_warning"
    kind = info.get("rateLimitType")
    windows = _windows(info.get("unifiedWindows"))
    utilization = _share(info.get("utilization"))
    if utilization is None and isinstance(kind, str):
        utilization = windows.get(kind, {}).get("utilization")
    report = {
        "status": status,
        "rate_limit_type": kind if isinstance(kind, str) and WINDOW.match(kind) else None,
        "resets_at": unix_time(info.get("resetsAt")),
        "utilization": utilization,
        "windows": windows or None,
    }
    return {key: value for key, value in report.items() if value is not None}


class Limits:
    def __init__(self, run: Run):
        self.run = run
        self.rejected: dict | None = None
        self.moves = 0
        self.reports: asyncio.Task | None = None
        self.prompt = FAILOVER_PROMPT

    def limit_vars(self) -> tuple[str, ...]:
        adapter = getattr(getattr(self.run, "agent", None), "adapter", None)
        return getattr(adapter, "limit_vars", None) or (OAUTH_TOKEN,)

    def lease_id(self) -> int | None:
        names = self.limit_vars()
        for lease in self.run.credentials.leases:
            if lease.is_env and lease.provider == "secret" and lease.env_var in names:
                return lease.id
        return None

    def see(self, agent, event: AgentEvent) -> None:
        report = rate_limit_of(event)
        if report is None:
            return
        lease = self.lease_id()
        if report["status"] != "rejected":
            if lease is not None and self.run.credentials.hub is not None:
                self.reports = self.run.spawn(self._usage(lease, report, self.reports))
            return
        if self.rejected is None:
            self.rejected = report
            if lease is not None:
                self.run.note("The agent's account hit its usage limit: stopping the agent.")
                self.run.spawn(agent.interrupt())

    async def _usage(self, lease: int, report: dict, before: asyncio.Task | None) -> None:
        from evo_agents.worker.hubapi import HubProblem  # aiohttp is the worker extra's: a core install imports limits

        await self._sent(before)
        try:
            await self.run.credentials.hub.rate_limit(self.run.id, {"lease_id": lease, **report})
        except HubProblem as exc:
            log.info("usage not reported", extra={"run_id": self.run.id, "error": str(exc)})

    @staticmethod
    async def _sent(report: asyncio.Task | None) -> None:
        if report is not None and not report.done():
            await asyncio.wait({report})

    async def after(self, outcome: Outcome) -> Outcome | None:
        rejected, self.rejected = self.rejected, None
        if outcome.completed:
            return outcome
        if outcome.auth and rejected is None:
            said = f"the agent's account failed to authenticate ({outcome.auth})"
            return await self._move(outcome, {"status": AUTH_STATUS}, said, "account_auth")
        if outcome.disabled and rejected is None:
            said = f"the agent's account had its Claude Code access disabled ({outcome.disabled})"
            return await self._move(outcome, {"status": DISABLED_STATUS}, said, "account_disabled")
        limit = rejected or outcome.limit
        if limit is None:
            return outcome
        kind = f" ({limit['rate_limit_type']})" if limit.get("rate_limit_type") else ""
        return await self._move(outcome, limit, f"the agent's account hit its usage limit{kind}", "rate_limit")

    async def _move(self, outcome: Outcome, report: dict, said: str, cause: str) -> Outcome | None:
        lease, hub = self.lease_id(), self.run.credentials.hub
        fail = partial(self._failed, outcome, cause=cause, ready_at=report.get("resets_at"))
        if lease is None or hub is None:
            return fail(f"{said}; the run holds no account of the hub to move")
        if self.moves >= MAX_FAILOVERS:
            return fail(f"{said}; the run moved {self.moves} times already")
        from evo_agents.worker.hubapi import HubProblem  # aiohttp is the worker extra's: a core install imports limits

        await self._sent(self.reports)
        try:
            answer = await hub.rate_limit(self.run.id, {"lease_id": lease, **report})
        except HubProblem as exc:
            return fail(f"{said}; the hub moved the run to no other account ({exc})")
        if answer.get("action") == "failover" and await self.run.credentials.swap() and self.lease_id() != lease:
            self.moves += 1
            self.prompt = FAILOVER_PROMPTS.get(cause, FAILOVER_PROMPT)
            what = WHAT.get(cause, "hit its usage limit")
            self.run.note(
                f"The agent's account {what}: the run goes on with account secret {answer.get('secret_id')} "
                f"(failover {answer.get('failovers')}) in the same session."
            )
            return None
        if answer.get("action") == "wait" and cause == "rate_limit":
            waits = self._wait(outcome, answer, said)
            if waits is not None:
                return waits
        reason = answer.get("reason") or "the hub moved the run to no other account"
        return fail(f"{said}; {reason}", ready_at=answer.get("ready_at") or report.get("resets_at"))

    def _wait(self, outcome: Outcome, answer: dict, said: str) -> Outcome | None:
        from evo_agents.worker.runner.decisions import note_decision  # it imports the hub client: imported when used

        decision_id = answer.get("decision_id")
        if not run_kinds.of(self.run.spec.get("kind")).parks or not isinstance(decision_id, int):
            return None
        note_decision(self.run.daemon.home, self.run.id, decision_id)
        self.run.note(
            f"{said[0].upper()}{said[1:]}; {answer.get('reason') or 'no other account is ready'}: the run waits "
            f"until {answer.get('ready_at') or 'an account is ready'} (decision #{decision_id}), holding no worker "
            "once it parks, and goes on in the same session."
        )
        return Outcome(True, None, outcome.usage, outcome.summary)

    def _failed(self, outcome: Outcome, why: str, *, cause: str, ready_at: str | None) -> Outcome:
        error = f"{why}; an account is ready again at {ready_at}" if ready_at else why
        if cause == "account_auth":
            error += f": {LOG_IN_AGAIN}"
        elif cause == "account_disabled":
            error += f": {ASK_ADMIN}"
        self.run.note(error[0].upper() + error[1:] + ".")
        return Outcome(False, error, outcome.usage, outcome.summary, cause=cause)
