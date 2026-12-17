"""``evo-agents hub loop``: the Loop of a project, and the baseline of a goal aimed at an SRS document."""

from __future__ import annotations

import argparse
from typing import Any

from evo_agents.clikit import Arg, Group, Result, Table, Text, UsageError, Views, returns_array, returns_object
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext, ProjectResource, when
from evo_agents.hub.client import HubError
from evo_agents.hub.srs.baseline import FIX_STATES, SET_STATES

LOOP_KEYS = (
    "project",
    "enabled",
    "breaker",
    "breaker_reason",
    "tripped_at",
    "resumed_by",
    "resumed_at",
    "cursor",
    "ticked_at",
    "items",
    "delivering",
)


BASELINE_KEYS = (
    "project",
    "goal",
    "document",
    "heading",
    "confirmed",
    "confirmed_at",
    "confirmed_by",
    "graph",
    "why",
    "counts",
    "items",
    "cancelled",
)
ITEM_STATES = ("queued", "done", "cancelled")  # loop.item_state.SETTABLE
ITEM_KEYS = ("project", "id", "kind", "key", "state", "reason", "was")
ADOPT_KEYS = ("project", "goal", "plan", "item", "state", "reason", "use_cases", "delivered")
SHOWN_EVIDENCE = 3
GOAL = Arg("--goal", required=True, metavar="G-N", help="the goal's code (G-<number>) or alias")


class Loop(ProjectResource):
    collection = "loop"

    def status(self) -> Any:
        return self.call("GET")

    def goals(self) -> list[dict]:
        return self.call("GET", "goals")

    def items(self, args: argparse.Namespace) -> dict:
        return self.call(
            "GET",
            "items",
            state=args.state,
            kind=args.kind,
            goal=args.goal,
            problem=args.problem,
            opportunity=args.opportunity,
            open="true" if args.open else None,
            limit=args.limit,
        )

    def resume(self) -> Any:
        return self.call("POST", "resume")

    def adopt(self, body: dict) -> Any:
        return self.call("POST", "adopt", body=body)

    def set_item(self, item: int, state: str) -> Any:
        return self.call("POST", f"items/{item}/state", body={"state": state})


class Baselines(ProjectResource):
    collection = "goals"

    def get(self, goal: str) -> Any:
        return self.call("GET", goal, "baseline")

    def fix(self, goal: str, body: dict) -> Any:
        return self.call("POST", goal, "baseline", "fix", body=body)

    def confirm(self, goal: str) -> Any:
        return self.call("POST", goal, "baseline", "confirm")


def status_lines(found: dict) -> list[str]:
    project = found["project"]
    lines = [f"The Loop of project {project} is {'on' if found['enabled'] else 'off'}."]
    if found["breaker"] == "tripped":
        lines += [
            f"Its breaker tripped at {when(found['tripped_at'])} UTC: {found['breaker_reason']}",
            f"  an admin resets it: evo-agents hub loop resume --project {project}",
        ]
    else:
        reset = f", reset by {found['resumed_by']} at {when(found['resumed_at'])} UTC" if found["resumed_by"] else ""
        lines.append(f"Its breaker is armed{reset}.")
    ticked = f"{when(found['ticked_at'])} UTC" if found["ticked_at"] else "never"
    lines.append(f"Cursor at event {found['cursor']}; last tick {ticked}.")
    counts = ", ".join(f"{state} {count}" for state, count in sorted(found["items"].items()))
    lines.append(f"Work items: {counts or 'none'}.")
    held = found.get("delivering") or []
    if held:
        lines.append(f"Use cases delivering ({len(held)}):")
        for case in held:
            waits = "; ".join(wait_text(wait) for wait in case["waiting_on"]) or "its deliver"
            lines.append(f"  {case['document']} {case['code']}: waits on {waits}")
    return lines


def wait_text(wait: dict) -> str:
    if wait.get("on") == "release_branch":
        pr = f" (PR {wait['pr']})" if wait.get("pr") else ""
        return f"release_branch {wait.get('branch') or '?'} of {wait.get('repo')}{pr}"
    named = ", ".join(wait.get("criteria") or [])
    person = f", a member's verdict on {', '.join(wait['person'])}" if wait.get("person") else ""
    return f"{wait.get('on')} {named}{person}".rstrip()


def fixes(pairs: list[str] | None, what: str) -> dict[str, str]:
    found = {}
    for pair in pairs or []:
        name, _, state = pair.rpartition("=")
        if not name.strip() or state not in SET_STATES:
            raise HubError(f"{what} {pair!r}: write NAME=STATE with STATE one of {', '.join(SET_STATES)}")
        found[name.strip()] = state
    return found


def baseline_lines(found: dict) -> list[str]:
    scope = f"{found['document']}" + (f", under {found['heading']}" if found["heading"] else "")
    counts = ", ".join(f"{state} {count}" for state, count in sorted(found["counts"].items()))
    lines = [f"Baseline of goal {found['goal']} on SRS document {scope}: {counts or 'no approved use case'}."]
    if not found["graph"]:
        lines.append(f"The knowledge graph could not be read: {found['why']}. Every use case without a row is unknown.")
    for state in ("delivered", "undelivered", "unknown", "delivering"):
        held = [item for item in found["items"] if item["state"] == state]
        if not held:
            continue
        lines.append(f"{state} ({len(held)}):")
        for item in held:
            lines.append(f"  {item['code']}  {item['title']}  [{item['source']}] {item['reason']}".rstrip())
            if item.get("waiting_on"):
                lines.append(f"      waits on {'; '.join(wait_text(wait) for wait in item['waiting_on'])}")
            if item.get("no_acceptance"):
                lines.append("      delivered with no acceptance criteria")
            for line in item["evidence"][:SHOWN_EVIDENCE]:
                lines.append(f"      {line['kind']}: {line['title'] or line['ref']}")
    if found.get("cancelled"):
        builds = ", ".join(f"#{item}" for item in found["cancelled"])
        lines.append(
            f"Cancelled builds of the Loop {builds}: the use cases set leave them, the others go back to the backlog."
        )
    if found["confirmed"]:
        lines.append(f"Confirmed by {found['confirmed_by']} at {when(found['confirmed_at'])} UTC.")
    else:
        lines.append(
            f"Not confirmed: the Loop makes no build for goal {found['goal']} yet, and unknown use cases never enter "
            f"its backlog. Fix with --set CODE=STATE, --heading HEADING=STATE or --unknown STATE; then "
            f"evo-agents hub loop baseline --goal {found['goal']} --confirm"
        )
    return lines


class LoopStatus(HubCommand):
    name = "status"
    help = "whether the Loop is on, its breaker, cursor and work items by state"
    arguments = (PROJECT,)
    output = returns_object(*LOOP_KEYS, schema="ProjectLoop")

    def run(self, ctx: HubContext) -> Result:
        found = Loop.of(ctx).status()
        return Result(found, Text(*status_lines(found)))


class LoopGoals(HubCommand):
    name = "goals"
    help = "each goal's current value, whether it meets its target, overdue date and work items by state"
    arguments = (PROJECT,)
    output = returns_array("code", "value", "reached", "overdue_since", "items", schema="LoopGoal")

    def run(self, ctx: HubContext) -> Result:
        found = Loop.of(ctx).goals()
        columns = ("CODE", "VALUE", "REACHED", "OVERDUE SINCE", "WORK ITEMS")
        rows = []
        for goal in found:
            value = goal["value"] if goal["value"] is not None else "-"
            reached = {True: "yes", False: "no", None: "-"}[goal["reached"]]
            counts = ", ".join(f"{state} {n}" for state, n in goal["items"].items() if n)
            rows.append((goal["code"], value, reached, goal.get("overdue_since") or "-", counts or "none"))
        return Result(found, Table(columns, rows, f"Project {ctx.project} has no goals."))


class LoopItems(HubCommand):
    name = "items"
    help = "list work items with their state, reason and link to the chain of work"
    arguments = (
        PROJECT,
        Arg("--open", action="store_true", help="exclude done and cancelled items"),
        Arg("--state", help="one state, e.g. waiting_human for items that need a person"),
        Arg("--kind", help="one kind of work, e.g. build or deliver"),
        Arg("--goal", metavar="G-N", help="directly linked to this goal code or alias"),
        Arg("--problem", metavar="P-N", help="linked to this problem"),
        Arg("--opportunity", metavar="O-N", help="linked to this opportunity"),
        Arg("--limit", type=int, metavar="N", help="newest N matches, 1 to 500 (default 200)"),
    )
    output = returns_object("project", "items", "more", schema="LoopItems")

    def check(self, args: argparse.Namespace) -> None:
        if args.open and args.state in ("done", "cancelled"):
            raise UsageError(f"--open excludes items in state {args.state}")
        if args.limit is not None and not 1 <= args.limit <= 500:
            raise UsageError("--limit must be between 1 and 500")

    def run(self, ctx: HubContext) -> Result:
        found = Loop.of(ctx).items(ctx.args)
        if ctx.args.json:
            return Result(found)
        columns = ("ITEM", "GOAL", "KIND", "STATE", "REASON", "RUN", "CHAIN")
        rows = []
        for item in found["items"]:
            link = f"{ctx.hub.url}/p/{ctx.project}/loop/items/{item['id']}"
            run = f"#{item['run']}" if item["run"] is not None else "-"
            rows.append(
                (item["id"], item["goal"] or "-", item["kind"], item["state"], item["reason"] or "-", run, link)
            )
        table = Table(columns, rows, f"No matching work items in project {ctx.project}.")
        if found["more"]:
            return Result(
                found, Views(table, Text("More items match. Narrow the filters or raise --limit (up to 500)."))
            )
        return Result(found, table)


class LoopResume(HubCommand):
    name = "resume"
    help = "reset the breaker of the Loop that tripped (the admin role on the project)"
    arguments = (PROJECT,)
    output = returns_object(*LOOP_KEYS, schema="ProjectLoop")

    def run(self, ctx: HubContext) -> Result:
        found = Loop.of(ctx).resume()
        return Result(
            found, Text(f"Reset the breaker of the Loop of project {found['project']}: it goes on from its next tick.")
        )


class LoopItem(HubCommand):
    name = "item"
    help = "set a work item of the Loop queued, done or cancelled (the writer role on the project)"
    arguments = (
        Arg("item", metavar="ITEM", type=int, help="the work item's id from `evo-agents hub loop items`"),
        Arg(
            "--state", required=True, choices=ITEM_STATES, help="queued: hand it out again; done or cancelled: close it"
        ),
        PROJECT,
    )
    output = returns_object(*ITEM_KEYS, schema="LoopItemState")

    def run(self, ctx: HubContext) -> Result:
        found = Loop.of(ctx).set_item(ctx.args.item, ctx.args.state)
        if found["state"] == found["was"]:
            line = (
                f"Work item #{found['id']} ({found['kind']}) of project {found['project']} is {found['state']} already."
            )
        else:
            line = (
                f"Work item #{found['id']} ({found['kind']}) of project {found['project']} is {found['state']} now, "
                f"was {found['was']}."
            )
        return Result(found, Text(line))


class LoopBaseline(HubCommand):
    name = "baseline"
    help = "the baseline of a goal that aims at an SRS document: preview, fix by code or heading, confirm once"
    arguments = (
        GOAL,
        Arg("--confirm", action="store_true", help="confirm the baseline, once (the admin role)"),
        Arg(
            "--set", action="append", metavar="CODE=STATE", help="set one use case to delivered, undelivered or unknown"
        ),
        Arg("--heading", action="append", metavar="HEADING=STATE", help="set every use case under a heading"),
        Arg("--unknown", choices=FIX_STATES, help="set every use case still unknown to this"),
        Arg(
            "--cancel-builds",
            action="store_true",
            help="also set a use case a build of the Loop holds and cancel that build, so no author run of it is "
            "handed out again (e.g. a use case built outside the project: --set CODE=unknown --cancel-builds)",
        ),
        Arg("--reason", help="why, kept with each use case set (e.g. 'built in another repository')"),
        PROJECT,
    )
    output = returns_object(*BASELINE_KEYS, schema="SrsBaseline")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        baselines = Baselines.of(ctx)
        body = {
            "codes": fixes(args.set, "--set"),
            "headings": fixes(args.heading, "--heading"),
            "unknown": args.unknown,
        }
        fixing = body["codes"] or body["headings"] or body["unknown"]
        if (args.cancel_builds or args.reason) and not fixing:
            raise HubError("--cancel-builds and --reason go with --set, --heading or --unknown")
        if fixing:
            found = baselines.fix(args.goal, body | {"cancel_builds": args.cancel_builds, "reason": args.reason})
        else:
            found = baselines.get(args.goal)
        if args.confirm:
            found = baselines.confirm(args.goal)
        return Result(found, Text(*baseline_lines(found)))


class LoopAdopt(HubCommand):
    name = "adopt"
    help = "adopt a plan of the project as a deliver of the Loop for use cases of a goal's SRS document"
    arguments = (
        Arg("plan", help="the id of a plan on the hub, active or completed"),
        GOAL,
        Arg("--use-cases", nargs="+", required=True, metavar="CODE", help="the use cases the plan delivers"),
        PROJECT,
    )
    output = returns_object(*ADOPT_KEYS, schema="LoopAdopted")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        found = Loop.of(ctx).adopt({"plan": args.plan, "goal": args.goal, "use_cases": args.use_cases})
        delivered = " (delivered)" if found["delivered"] else " (delivering)"
        return Result(
            found,
            Text(
                f"adopted plan {found['plan']} for goal {found['goal']} as work item #{found['item']} ({found['state']})",
                "use cases: " + ", ".join(found["use_cases"]) + delivered,
            ),
        )


LOOP = Group(
    "loop",
    "the Loop of a project: its state, the reset of its breaker, the state of a work item and the baseline of a goal",
    [LoopStatus(), LoopGoals(), LoopItems(), LoopResume(), LoopItem(), LoopBaseline(), LoopAdopt()],
)
