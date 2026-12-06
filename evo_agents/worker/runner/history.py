"""A history run (kind ``history``): the night's reading of the project's sessions and runs with a cheap model, which
writes a facet of each.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from evo_agents.hub.curator import core as curator
from evo_agents.hub.curator import history
from evo_agents.infra.text import shorten
from evo_agents.worker.hubapi import OUTAGE_TRIES, HubProblem, hub_retry
from evo_agents.worker.runner import access
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed, wait_or
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.sender import transient
from evo_agents.worker.runner.sessions import LARGEST, add_usage
from evo_agents.worker.runner.transitions import MAX_SUMMARY_CHARS

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


class Turns:
    def __init__(self):
        self.turns = 0

    def __call__(self, kind: str, body: dict) -> None:
        if kind == "usage_update" and isinstance(body.get("numTurns"), int):
            self.turns += body["numTurns"]


def _cost(usage) -> float:
    return curator.run_cost(usage) if isinstance(usage, dict) else 0.0


class HistoryRun(RunKind):
    traits = run_kinds.KINDS["history"]
    chat = False
    watches = False
    uploads_diff = False
    leaves_branch = False

    def __init__(self, run: Run):
        self.run = run
        spec = (run.curator or {}).get("history") or {}
        self.batch_turns = int(spec.get("batch_turns") or history.BATCH_TURNS)
        self.naming_share = float(spec.get("naming_share") or history.NAMING_SHARE)
        run.title = run.spec.get("title") or "history"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(run, self.directory, after_turn=self.no_more)
        self.total = curator.budget_of(run.spec) or {}
        self.spent_usd = 0.0
        self.turns = 0
        self.used: list[float] = []
        self.usages: list = []
        self.counts = {"stored": 0, "stale": 0, "failed": 0, "named": 0}
        self.batches = 0
        self.waiting: int | None = None
        self.capped: str | None = None

    async def no_more(self) -> list[dict]:
        return []

    async def steps(self) -> None:
        run = self.run
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: the reading of project {run.project}'s history "
            f"with {run.spec.get('model') or 'the runtime model'} on {run.runtime}, in batches, timeout "
            f"{run.timeout_s // 60} min of agent time. It reads no repo and pushes nothing."
        )
        cls = run.agent.runtime_class()
        await access.take_credentials(run, [])
        run.check()
        self.directory.claim("queue the history run again")
        self.directory.enter()
        self.directory.save()
        emptied = await self.facets(cls, keep=self.naming_share)
        await self.name(cls)
        if not emptied:
            await self.facets(cls, keep=0.0)
        await self.end()

    def room(self) -> float:
        run, total, shares = self.run, self.total, []
        if total.get("max_usd"):
            shares.append(1 - self.spent_usd / total["max_usd"])
        if total.get("max_seconds"):
            shares.append(1 - (run.watchdog.spent_before + run.agent_seconds()) / total["max_seconds"])
        if total.get("max_turns"):
            shares.append(1 - self.turns / total["max_turns"])
        return min(shares) if shares else 1.0

    def fits(self, keep: float) -> bool:
        if self.capped is not None:
            return False
        if self.total.get("max_usd") is not None and self.total["max_usd"] - self.spent_usd < curator.MIN_RUN_USD:
            return False
        return self.room() - max(self.used, default=0.0) > keep

    def session_budget(self) -> dict | None:
        if not self.total:
            return None
        found = {key: self.total.get(key) for key in curator.BUDGET_KEYS}
        if found.get("max_usd") is not None:
            found["max_usd"] = round(max(found["max_usd"] - self.spent_usd, curator.MIN_RUN_USD), 4)
        turns = found.get("max_turns")
        found["max_turns"] = self.batch_turns if turns is None else max(1, min(self.batch_turns, turns - self.turns))
        return {**found, "spent_usd": 0.0, "spent_seconds": 0.0}

    async def ask(self, cls, prompt: str) -> str | None:
        run = self.run
        before = self.room()
        budget = self.session_budget()
        if budget is not None:
            run.spec["budget"] = budget
        run.watchdog.spent_usd = 0.0
        turns = Turns()
        run.listeners.append(turns)
        usage, message = None, None
        try:
            await self.conversation.turns(cls, prompt, None)
            usage = run.outcome.usage if run.outcome else None
            message = run.outcome.summary if run.outcome else None
        except RunFailed as exc:
            usage = exc.fields.get("usage")
            if not exc.fields.get("cap"):
                raise
            self.capped = exc.fields["cap"]
            run.note(f"The run's {self.capped} cap stopped the agent: the items of its batch wait for the next night.")
        finally:
            run.listeners.remove(turns)
            self.usages.append(usage)
            self.spent_usd += _cost(usage)
            self.turns += turns.turns or 1
            self.used.append(max(before - self.room(), 0.0))
        return message

    async def facets(self, cls, *, keep: float) -> bool:
        while self.fits(keep):
            self.run.check()
            batch = await self.call("next", {"clusters": False})
            self.waiting = batch.get("waiting")
            items = batch.get("items") or []
            if not items:
                return True
            message = await self.ask(cls, history.facet_prompt(self.run.project, items))
            self.batches += 1
            if message is None and self.capped is not None:
                return False
            found, problems = history.facets_of(message, [item["item"] for item in items])
            reported = []
            for item in items:
                name = item["item"]
                entry = {"item": name, "fingerprint": item["fingerprint"]}
                reported.append(
                    {**entry, "facet": found[name]} if name in found else {**entry, "error": problems[name]}
                )
            await self.report({"facets": reported})
        return False

    async def name(self, cls) -> None:
        if not self.fits(0.0):
            return
        batch = await self.call("next", {"clusters": True})
        groups, named = batch.get("groups") or [], batch.get("named") or []
        if not groups:
            return
        message = await self.ask(cls, history.naming_prompt(self.run.project, groups, named))
        if message is None:
            return
        names = history.names_of(message, [group["key"] for group in groups], [item["key"] for item in named])
        if names:
            await self.report({"names": [{"key": key, **name} for key, name in sorted(names.items())]})

    async def call(self, what: str, body: dict) -> dict:
        run = self.run
        hub = run.daemon.hub
        send = hub.history_next if what == "next" else hub.history_report

        async def pause(seconds: float) -> None:
            await wait_or(run.daemon.hard_stop, seconds)
            run.check()

        # a slow or redeployed hub fails one call, not the night's run; a report sent twice stores nothing new
        policy = replace(hub_retry(OUTAGE_TRIES), retry_on=lambda exc: isinstance(exc, HubProblem) and transient(exc))
        try:
            return await policy.acall(lambda: send(run.id, body, run.history_key), sleep=pause)
        except HubProblem as exc:
            raise RunFailed(f"the hub did not answer the history run's {what}: {exc}") from None

    async def report(self, body: dict) -> None:
        found = await self.call("report", body)
        for key in self.counts:
            self.counts[key] += int(found.get(key) or 0)
        if isinstance(found.get("waiting"), int):
            self.waiting = found["waiting"]

    async def end(self) -> None:
        run, counts = self.run, self.counts
        said = (
            f"Wrote {counts['stored']} facet(s) of the model in {self.batches} batch(es) and named "
            f"{counts['named']} group(s); {counts['failed']} item(s) got none and wait, {counts['stale']} changed "
            "since they were read."
        )
        left = "Nothing waits." if not self.waiting else f"{self.waiting} item(s) wait for the next night."
        if self.capped is not None:
            left = f"The {self.capped} cap stopped it; {self.waiting or 'the other'} item(s) wait for the next night."
        summary = f"{said} {left}"
        run.summary = summary
        run.note(summary, **counts)
        usage = None
        for found in self.usages:
            usage = add_usage(usage, found, largest=LARGEST)
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        await run.reports.end("done", summary=shorten(summary, MAX_SUMMARY_CHARS), usage=usage)
