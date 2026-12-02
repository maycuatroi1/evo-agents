"""The usage limit of the account a headless agent runs on, and the move to another account (``docs/credentials.md``,
section "Accounts").

Claude Code says how much of its account's usage the session has spent in a ``rate_limit_event``, which its adapter
passes on raw as an ``output`` event: ``{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed",
"resetsAt": 1791507000, "rateLimitType": "five_hour", "overageStatus": "rejected", "isUsingOverage": false,
"unifiedWindows": {"five_hour": {"utilization": 0.01, "resetsAt": 1791507000}, ...}}}``, ``status`` being ``allowed``,
``allowed_warning`` (with ``utilization`` and ``surpassedThreshold``) or ``rejected``. While the run holds a lease of
CLAUDE_CODE_OAUTH_TOKEN, each one is reported to the hub (``WorkerHub.rate_limit``) with the lease's id, and the hub
keeps the usage on the account; an older hub refuses it and nothing else changes. The reports of one run reach the
hub in the order of the events: each usage report waits for the one before it, and the report of a limit waits for
them all, so the hub never keeps an ``allowed`` sent before a ``rejected`` as the account's last usage.

A ``rejected`` event, unless the CLI goes on with overage, means the account hit its limit: the agent is stopped. The
same holds when the turn ended with an error that reads as a usage limit (``claude_code.limit_of_text``, which the
adapter puts in ``Outcome.limit``). Once the agent ended, ``Limits.after`` reports the limit: when the hub answers
``failover`` the run asks for its leases again (``RunCredentials.swap``), which puts the new account's value in memory,
in the agent's environment and on the run's socket, notes the move, and a new agent goes on in the same session with
FAILOVER_PROMPT; else, or with no lease to move, an older hub, or one that did not answer, the run fails with cause
``rate_limit`` and the earliest time an account is ready again. Each note names an account by its secret's id, never its
name or value. A run moves at most MAX_FAILOVERS times here, whatever the hub answers.

When no other account is ready, the hub has a run of a kind that waits (plan, chat: ``run_kinds.Kind.waits``) wait
for one, on a daemon whose heartbeat says ``limit_waits``: it answers ``wait`` instead of ``stop``, with the wait
decision it opened, which wakes when an account is ready (``ready_at``). The run notes it in its file of decisions, as a wait the
agent asked would be, and the agent's turn ends completed: the run waits on the decision, the hub parks it, and when
the wait wakes the run resumes in the same session with the account ready then and a message saying why it stopped.
A codex or opencode agent's limit comes from the error its turn ended with (``runtimes.usage_limits``), on the lease
of the variable its adapter names (``Adapter.limit_vars``).

A turn that ended because the account failed to authenticate (``claude_code.auth_failure_of``: the API refused its
token, a 401; ``Outcome.auth``) is reported the same way with status ``unauthorized`` (AUTH_STATUS): the hub cools the
account down and moves the run, and a new agent goes on with AUTH_FAILOVER_PROMPT; else the run fails with cause
``account_auth`` and an error that says to log in again.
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
# What the agent is told when it goes on in its session with another account.
FAILOVER_PROMPT = (
    "The account this session ran on hit its usage limit, and the run goes on with another account. Go on with the "
    "task of the run from where the session and the working tree stand now, and finish it as the first message of "
    f"this session asks, writing {runs.RESULT_FILE} at the end."
)
AUTH_STATUS = "unauthorized"  # what the hub hears of an account that failed to authenticate
AUTH_FAILOVER_PROMPT = FAILOVER_PROMPT.replace("hit its usage limit", "failed to authenticate")
LOG_IN_AGAIN = (
    "log in again: `evo-agents hub account login` renews an account of the hub, `claude` and /login a machine's own"
)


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
    """The report of a ``rate_limit_event`` the agent's CLI wrote, as ``WorkerHub.rate_limit`` sends it without the
    lease: status, rate_limit_type, resets_at, utilization and windows; None for any other event. A rejected limit
    the CLI goes on past with overage counts as allowed_warning."""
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
    """The usage limit of the account of one run's agent, as the module says."""

    def __init__(self, run: Run):
        self.run = run
        self.rejected: dict | None = None  # the limit a rejected event of the agent that runs now gave
        self.moves = 0
        self.reports: asyncio.Task | None = None  # the last usage report sent, which the next one waits for
        self.prompt = FAILOVER_PROMPT  # what the agent after the last move is told

    def limit_vars(self) -> tuple[str, ...]:
        """The variables of the model account whose limit the run's runtime reports (``Adapter.limit_vars``):
        CLAUDE_CODE_OAUTH_TOKEN before its agent started, or for a runtime that names none."""
        adapter = getattr(getattr(self.run, "agent", None), "adapter", None)
        return getattr(adapter, "limit_vars", None) or (OAUTH_TOKEN,)

    def lease_id(self) -> int | None:
        """The id of the run's lease of the model account its runtime reports the limit of (``limit_vars``), the
        account the hub may move; None for none."""
        names = self.limit_vars()
        for lease in self.run.credentials.leases:
            if lease.is_env and lease.provider == "secret" and lease.env_var in names:
                return lease.id
        return None

    def see(self, agent, event: AgentEvent) -> None:
        """An event of the agent: report a rate_limit_event's usage, and stop the agent on a rejected one."""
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
        except HubProblem as exc:  # an older hub, or one that did not answer: the usage is not kept
            log.info("usage not reported", extra={"run_id": self.run.id, "error": str(exc)})

    @staticmethod
    async def _sent(report: asyncio.Task | None) -> None:
        """Wait until ``report`` reached the hub, failed or was cancelled; raise nothing of its own."""
        if report is not None and not report.done():
            await asyncio.wait({report})

    async def after(self, outcome: Outcome) -> Outcome | None:
        """How the agent's end counts once its usage limit, or its account's failed authentication, is reported: None
        when the run moved to another account and goes on in the same session; else ``outcome``, or one failed with
        cause rate_limit or account_auth."""
        rejected, self.rejected = self.rejected, None
        if outcome.completed:
            return outcome
        if outcome.auth and rejected is None:
            said = f"the agent's account failed to authenticate ({outcome.auth})"
            return await self._move(outcome, {"status": AUTH_STATUS}, said, "account_auth")
        limit = rejected or outcome.limit
        if limit is None:
            return outcome
        kind = f" ({limit['rate_limit_type']})" if limit.get("rate_limit_type") else ""
        return await self._move(outcome, limit, f"the agent's account hit its usage limit{kind}", "rate_limit")

    async def _move(self, outcome: Outcome, report: dict, said: str, cause: str) -> Outcome | None:
        """Report ``report`` of the run's account to the hub and go on with the account it moves the run to (None),
        else the run failed with ``cause``."""
        lease, hub = self.lease_id(), self.run.credentials.hub
        fail = partial(self._failed, outcome, cause=cause, ready_at=report.get("resets_at"))
        if lease is None or hub is None:
            return fail(f"{said}; the run holds no account of the hub to move")
        if self.moves >= MAX_FAILOVERS:
            return fail(f"{said}; the run moved {self.moves} times already")
        from evo_agents.worker.hubapi import HubProblem  # aiohttp is the worker extra's: a core install imports limits

        await self._sent(self.reports)  # the usage the agent reported before its limit reaches the hub first
        try:
            answer = await hub.rate_limit(self.run.id, {"lease_id": lease, **report})
        except HubProblem as exc:
            return fail(f"{said}; the hub moved the run to no other account ({exc})")
        if answer.get("action") == "failover" and await self.run.credentials.swap() and self.lease_id() != lease:
            self.moves += 1
            self.prompt = AUTH_FAILOVER_PROMPT if cause == "account_auth" else FAILOVER_PROMPT
            what = "failed to authenticate" if cause == "account_auth" else "hit its usage limit"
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
        """The hub's wait for an account (``runs.LIMIT_WAITS``): note its decision in the run's file of decisions, as
        `evo-agents worker wait` does, and end the agent's turn completed, so the run waits on it, parks, and resumes
        in the same session once an account is ready; None for a run whose agent does not wait, or an answer without
        the decision's id."""
        from evo_agents.worker.runner.decisions import note_decision  # it imports the hub client: imported when used

        decision_id = answer.get("decision_id")
        if not run_kinds.of(self.run.spec.get("kind")).waits or not isinstance(decision_id, int):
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
        self.run.note(error[0].upper() + error[1:] + ".")
        return Outcome(False, error, outcome.usage, outcome.summary, cause=cause)
