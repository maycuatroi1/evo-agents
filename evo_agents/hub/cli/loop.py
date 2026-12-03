"""``evo-agents hub loop status|resume|item|baseline|adopt``: the Loop of a project (plan loop-engine), over GET /v1/projects/{p}/loop and
POST .../loop/resume; ``baseline`` is the baseline of a goal that aims at an SRS document (plan srs-backlog-loop);
``adopt PLAN --goal G-n --use-cases CODE...`` makes a plan of the hub a deliver of the Loop for those use cases.

``status`` prints whether the Loop is on, its breaker, its cursor and last tick, and its work items by state; every
member of the project reads it. ``resume`` resets a breaker that tripped on too many work items in an hour, which takes
the admin role on the project: the Loop reads its events again and hands out runs from its next tick. The Loop is
turned on and off with the policy's ``loop.enabled`` (``evo-agents hub policy``). ``item ITEM --state STATE`` sets a
work item queued (handed out again), done or cancelled, which takes the writer role on the project.

``baseline --goal G-n`` previews what the hub proposes of each approved use case of the goal's document: delivered,
undelivered or unknown, with the evidence the knowledge graph gives. ``--set CODE=STATE`` and ``--heading HEADING=STATE``
(both repeatable, STATE delivered or undelivered) fix use cases by code and by heading (every use case under it),
``--unknown STATE`` sets all that are still unknown, and ``--confirm`` confirms the baseline once; the last three are
the admin role on the project. Until it is confirmed the Loop makes no build for the goal, and a use case left unknown
never enters its backlog.

Every command finds its project with ``--project``, or in the harness.yaml (``hub.project``) of the harness around the
current directory. ``--json`` prints what the hub answered. Standard library only, like the rest of the client.

The commands are classes of ``evo_agents.clikit`` (docs/structure.md, section Command classes): :class:`Loop` and
:class:`Baselines` are the gateways, and :data:`LOOP` their group.
"""

from __future__ import annotations

from typing import Any

from evo_agents.clikit import Arg, Group, Result, Text, returns_object
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext, ProjectResource, when
from evo_agents.hub.client import HubError
from evo_agents.hub.srs.baseline import FIX_STATES, SET_STATES

# The keys of the hub's answer these commands print with --json (the contract, `evo-agents hub contract print`).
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
SHOWN_EVIDENCE = 3  # lines of evidence printed under a use case
GOAL = Arg("--goal", required=True, metavar="G-N", help="the goal's code (G-<number>) or alias")


class Loop(ProjectResource):
    """The Loop of a project: GET /v1/projects/{p}/loop and the routes below it (Gateway)."""

    collection = "loop"

    def status(self) -> Any:
        return self.call("GET")

    def resume(self) -> Any:
        return self.call("POST", "resume")

    def adopt(self, body: dict) -> Any:
        return self.call("POST", "adopt", body=body)

    def set_item(self, item: int, state: str) -> Any:
        return self.call("POST", f"items/{item}/state", body={"state": state})


class Baselines(ProjectResource):
    """The baseline of a goal: GET /v1/projects/{p}/goals/{goal}/baseline and the routes below it (Gateway)."""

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
    """What a use case delivering waits on, as one phrase: a repo's release branch or criteria by id."""
    if wait.get("on") == "release_branch":
        pr = f" (PR {wait['pr']})" if wait.get("pr") else ""
        return f"release_branch {wait.get('branch') or '?'} of {wait.get('repo')}{pr}"
    named = ", ".join(wait.get("criteria") or [])
    person = f", a member's verdict on {', '.join(wait['person'])}" if wait.get("person") else ""
    return f"{wait.get('on')} {named}{person}".rstrip()


def fixes(pairs: list[str] | None, what: str) -> dict[str, str]:
    """``NAME=STATE`` options as {name: state}; HubError for one that is not."""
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
        Arg(
            "item", metavar="ITEM", type=int, help="the work item's id (`evo-agents hub loop status`, the Loop's page)"
        ),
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
    [LoopStatus(), LoopResume(), LoopItem(), LoopBaseline(), LoopAdopt()],
)
