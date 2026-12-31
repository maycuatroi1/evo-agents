"""``evo-agents hub run watch``: wait until a watched run, decision or plan step changes, then exit."""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from evo_agents.clikit import Arg, Result, UsageError
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.plan import Plans
from evo_agents.hub.cli.run.resources import Decisions, Runs
from evo_agents.hub.client import HubError, transient
from evo_agents.hub.plans.core import CLOSED_STEP_STATUSES
from evo_agents.hub.plans.writes import checked_plan_id
from evo_agents.hub.runs.core import SHOWN_STATES, TERMINAL_STATES

EXIT_NO_CHANGE = 3
DEFAULT_MINUTES = 360
MAX_MINUTES = 7 * 24 * 60  # a parked run is cancelled after a week (runs.PARKED_DAYS)
DEFAULT_EVERY = 60
MIN_EVERY_SECONDS = 15  # each look is a request per run and plan, and one for decisions
DECISIONS_PAGE = 200
QUIET_CATEGORIES = frozenset({"wait"})
ATTENTION_STATUSES = frozenset({"blocked", "descoped"})
FINAL_STATES = frozenset({*TERMINAL_STATES, "ended"})
QUESTION_CHARS = 100


def passing(exc: HubError) -> bool:
    return transient(exc) or (exc.status is not None and exc.status >= 500)


@dataclass(frozen=True)
class Look:
    runs: dict[int, str]
    decisions: dict[int, dict]
    plans: dict[str, dict[str, str]]
    page_floor: int | None = None


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _plan_option(text: str) -> tuple[str, tuple[str, ...]]:
    plan, colon, steps = text.partition(":")
    named = tuple(step.strip() for step in steps.split(",") if step.strip())
    if colon and not named:
        raise HubError(f"--plan {text!r} names no step after the colon")
    return checked_plan_id(plan), named


def watched_plans(given: list[str]) -> dict[str, tuple[str, ...]]:
    plans: dict[str, tuple[str, ...]] = {}
    for text in given:
        plan, steps = _plan_option(text)
        plans[plan] = tuple(dict.fromkeys((*plans.get(plan, ()), *steps)))
    return plans


def look(hub, project: str, runs: tuple[int, ...], plans: tuple[str, ...], decisions: bool) -> Look:
    states = {run: Runs(hub, project).get(run)["state"] for run in runs}
    opened: dict[int, dict] = {}
    floor = None
    if decisions:
        listed = Decisions(hub, project).open(DECISIONS_PAGE)
        if len(listed["decisions"]) >= DECISIONS_PAGE:
            floor = min(decision["id"] for decision in listed["decisions"])
        opened = {
            decision["id"]: decision
            for decision in listed["decisions"]
            if decision.get("category") not in QUIET_CATEGORIES
        }
    steps = {}
    for plan in plans:
        body = Plans(hub, project).get(plan)["body"]
        steps[plan] = {str(step["id"]): str(step.get("status") or "pending") for step in body.get("steps") or ()}
    return Look(states, opened, steps, floor)


def changes(
    first: Look, now: Look, named: dict[str, tuple[str, ...]], wanted: frozenset[str] = frozenset()
) -> list[str]:
    lines = []
    for run, state in now.runs.items():
        before = first.runs[run]
        if state != before and (not wanted or state in wanted):
            lines.append(f"run #{run}: {before} -> {state}")
    for decision_id, decision in now.decisions.items():
        if decision_id not in first.decisions:
            question = _clip(decision.get("question") or "", QUESTION_CHARS)
            verb = "newly seen on the page" if _below(decision_id, first.page_floor) else "opened"
            lines.append(f"decision #{decision_id} {verb} (run #{decision.get('run_id')}): {question}")
    for decision_id in first.decisions:
        if decision_id not in now.decisions:
            verb = "no longer seen on the page" if _below(decision_id, now.page_floor) else "closed"
            lines.append(f"decision #{decision_id} {verb}")
    for plan, steps in now.plans.items():
        before = first.plans[plan]
        for step in named.get(plan, ()):
            if step not in steps:
                lines.append(f"plan {plan}: step {step} is gone")
        for step, status in steps.items():
            was = before.get(step)
            if status != was and (step in named.get(plan, ()) or status in ATTENTION_STATUSES):
                lines.append(f"plan {plan}: step {step} {was or 'new'} -> {status}")
        if _closed(steps) and not _closed(before):
            lines.append(f"plan {plan}: every step is closed")
    return lines


def _below(decision_id: int, floor: int | None) -> bool:
    return floor is not None and decision_id < floor


def _closed(steps: dict[str, str]) -> bool:
    return bool(steps) and all(status in CLOSED_STEP_STATUSES for status in steps.values())


def summary(seen: Look, named: dict[str, tuple[str, ...]], decisions: bool = True) -> str:
    parts = [f"run #{run} {state}" for run, state in seen.runs.items()]
    if decisions:
        ids = ", ".join(f"#{decision_id}" for decision_id in sorted(seen.decisions))
        if seen.page_floor is None:
            parts.append(f"{len(seen.decisions)} open decision(s)" + (f" ({ids})" if ids else ""))
        else:
            parts.append(
                f"{len(seen.decisions)} open decision(s) seen on a full page of {DECISIONS_PAGE}, more may exist"
                + (f" ({ids})" if ids else "")
            )
    for plan, steps in seen.plans.items():
        closed = sum(status in CLOSED_STEP_STATUSES for status in steps.values())
        marks = [f"step {step} {steps.get(step, 'gone')}" for step in named.get(plan, ())]
        marks += [f"step {step} blocked" for step, status in steps.items() if status == "blocked"]
        parts.append(f"plan {plan} {closed}/{len(steps)} closed" + (f" ({', '.join(marks)})" if marks else ""))
    return "; ".join(parts)


@dataclass
class Clock:
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    wall: Callable[[], datetime] = lambda: datetime.now(UTC)


def _hhmm(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%H:%M")


def watch(
    hub,
    project: str,
    runs: tuple[int, ...],
    plans: dict[str, tuple[str, ...]],
    *,
    decisions: bool = True,
    wanted: frozenset[str] = frozenset(),
    minutes: int = DEFAULT_MINUTES,
    every: int = DEFAULT_EVERY,
    clock: Clock | None = None,
    out: Callable[[str], None] = lambda line: print(line, flush=True),
    warn: Callable[[str], None] = lambda line: print(line, file=sys.stderr, flush=True),
) -> int:
    clock = clock or Clock()
    started, deadline = clock.monotonic(), clock.monotonic() + minutes * 60
    until = clock.wall() + timedelta(minutes=minutes)
    outage = False
    read_at = until

    def take() -> Look | None:
        nonlocal outage, read_at
        try:
            seen = look(hub, project, runs, tuple(plans), decisions)
        except HubError as exc:
            if not passing(exc):
                raise
            if not outage:
                warn(f"note: the hub did not answer ({exc}); looking again every {every} s")
            outage = True
            return None
        if outage:
            warn("note: the hub answers again")
        outage = False
        read_at = clock.wall()
        return seen

    first = take()
    while first is None:
        left = deadline - clock.monotonic()
        if left <= 0:
            raise HubError(f"the hub did not answer a first look in {minutes} min")
        clock.sleep(min(every, left))
        first = take()
    for plan, steps in plans.items():
        missing = [step for step in steps if step not in first.plans[plan]]
        if missing:
            have = ", ".join(first.plans[plan]) or "none"
            raise HubError(f"plan {plan} has no step {', '.join(missing)}; its steps: {have}")
    said = summary(first, plans, decisions)
    if runs and not plans and all(state in FINAL_STATES for state in first.runs.values()):
        out(f"Nothing left to wait for: {said}.")
        return 0
    out(f"Watching until {_hhmm(until)} UTC, a look every {every} s: {said}.")
    now = first
    full_page = first.page_floor is not None
    outside: dict[int, list[str]] = {}
    while (left := deadline - clock.monotonic()) > 0:
        clock.sleep(min(every, left))
        read = take()
        if read is not None:
            now = read
            full_page = full_page or read.page_floor is not None
            for run, state in read.runs.items():
                if state != first.runs[run] and state not in outside.get(run, ()):
                    outside.setdefault(run, []).append(state)
        found = changes(first, now, plans, wanted)
        if found:
            after = round((clock.monotonic() - started) / 60)
            out(f"Changed at {_hhmm(clock.wall())} UTC, after {after} min:")
            for line in found:
                out(f"  {line}")
            out(f"Now: {summary(now, plans, decisions)}.")
            return 0
    if outage:
        out(
            f"Could not confirm the current state at {_hhmm(clock.wall())} UTC, after {minutes} min: "
            f"the hub did not answer the last look. Last successful read, at {_hhmm(read_at)} UTC: "
            f"{summary(now, plans, decisions)}."
        )
        return EXIT_NO_CHANGE
    if outside or full_page:
        said_at = f"No change seen in {minutes} min, at {_hhmm(clock.wall())} UTC"
        notes = [
            f"run #{run} changed state outside --state (first read {first.runs[run]}, later seen {', '.join(states)})"
            for run, states in outside.items()
        ]
        if full_page:
            notes.append(
                f"in the decisions observed: a read was a full page of {DECISIONS_PAGE}, "
                "so decisions past it may be missing"
            )
        out(f"{said_at}, {'; '.join(notes)}. Now: {summary(now, plans, decisions)}.")
        return EXIT_NO_CHANGE
    out(f"No change in {minutes} min, at {_hhmm(clock.wall())} UTC. Now: {summary(now, plans, decisions)}.")
    return EXIT_NO_CHANGE


DESCRIPTION = (
    "Look at the hub every --every seconds and exit 0 as soon as something changed against the first "
    "look: a run named moved to another state, a decision of the project opened or closed (a run's own wait "
    "aside), or a step of a plan watched turned blocked or descoped, changed status when it is named after "
    "PLAN:, or every step of the plan is closed. After --for minutes with no change it exits "
    f"{EXIT_NO_CHANGE}. A look the hub could not answer for a moment (a redeploy, 5xx) is skipped. Start it in "
    "the background of an interactive session: its exit wakes the agent. A plan run on a worker waits with "
    "`evo-agents worker wait` instead."
)


class RunWatch(HubCommand):
    name = "watch"
    help = (
        "wait until a run's state, an open decision of the project or a plan's step changes, then say what "
        "changed; for an agent's background wait"
    )
    parser_options = {"description": DESCRIPTION}
    arguments = (
        Arg("runs", metavar="RUN", type=int, nargs="*", help="a run's id, as `hub run list` shows it"),
        PROJECT,
        Arg(
            "--plan",
            action="append",
            metavar="PLAN[:STEP,...]",
            help="watch this plan's steps: a step turning blocked or descoped, or every step closed, wakes it; with "
            ":STEP (or :STEP,STEP), so does any change of those steps' status; repeat it for several plans",
        ),
        Arg(
            "--state",
            action="append",
            choices=SHOWN_STATES,
            metavar="STATE",
            help=f"wake only when a run named reaches one of these states, one of {', '.join(SHOWN_STATES)}; repeat "
            "it for several (default: any other state)",
        ),
        Arg("--no-decisions", dest="decisions", action="store_false", help="do not watch the project's open decisions"),
        Arg(
            "--for",
            dest="minutes",
            type=int,
            default=DEFAULT_MINUTES,
            metavar="MIN",
            help=f"give up after this many minutes with no change, exit {EXIT_NO_CHANGE} (default {DEFAULT_MINUTES})",
        ),
        Arg(
            "--every",
            type=int,
            default=DEFAULT_EVERY,
            metavar="SEC",
            help=f"seconds between looks, {MIN_EVERY_SECONDS} or more (default {DEFAULT_EVERY})",
        ),
    )

    def check(self, args: argparse.Namespace) -> None:
        if not args.runs and not args.plan and not args.decisions:
            raise UsageError("nothing to watch: name a run or a --plan, or leave decisions watched")
        if not 1 <= args.minutes <= MAX_MINUTES:
            raise UsageError(f"--for takes 1 to {MAX_MINUTES} minutes")
        if args.every < MIN_EVERY_SECONDS:
            raise UsageError(f"--every takes {MIN_EVERY_SECONDS} seconds or more")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        plans = watched_plans(args.plan or [])
        status = watch(
            ctx.hub,
            ctx.project,
            tuple(dict.fromkeys(args.runs)),
            plans,
            decisions=args.decisions,
            wanted=frozenset(args.state or ()),
            minutes=args.minutes,
            every=args.every,
            out=lambda line: print(line, file=ctx.out, flush=True),
        )
        return Result(None, status=status)
