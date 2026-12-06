"""``evo-agents hub stop``: stop the runs of a person, a unit or the whole hub, and lift the stop."""

from __future__ import annotations

import argparse

from evo_agents.clikit import Arg, Result, Text, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext, HubRoutes, call_object

STOP_KEYS = (
    "id",
    "scope",
    "target",
    "reason",
    "stopped_by",
    "stopped_at",
    "lifted_by",
    "lifted_at",
    "runs",
    "leases",
    "told",
)


class AutonomyStops(HubRoutes):
    base = "autonomy/stops"

    def stop(self, body: dict) -> dict:
        return call_object(self.hub, "POST", self.path, body)

    def lift(self, body: dict) -> dict:
        return call_object(self.hub, "POST", f"{self.path}/lift", body)


def stop_body(args) -> dict:
    if args.login is not None:
        body: dict = {"scope": "login", "login": args.login}
    elif args.unit is not None:
        body = {"scope": "unit", "unit": args.unit}
    else:
        body = {"scope": "all"}
    if args.reason and not args.lift:
        body["reason"] = args.reason
    return body


def stop_lines(view: dict) -> list[str]:
    if view["lifted_at"]:
        lines = [f"Stop #{view['id']} of {view['target']} lifted by {view['lifted_by']}: runs are queued again."]
    else:
        why = f" ({view['reason']})" if view["reason"] else ""
        lines = [f"Stop #{view['id']} of {view['target']}{why} holds: no new run of it is queued until it is lifted."]
        listed = ", ".join(f"#{run_id}" for run_id in view["runs"]) or "none"
        lines.append(f"Runs cancelled or asked to stop: {listed}; leases ended: {view['leases']}.")
    if view["told"]:
        lines.append(f"Told: {', '.join(view['told'])}.")
    return lines


SCOPES = (
    Arg("--login", help="a person's runs (yours, or of someone in a unit you lead)"),
    Arg("--unit", metavar="SLUG", help="the runs of everyone in this unit and the units below it"),
    Arg("--all", action="store_true", help="every run of the hub (a hub admin)"),
)


class Stop(HubCommand):
    name = "stop"
    help = "stop autonomy S4: cancel the runs of a person, a unit or the hub and hold new ones until --lift"
    arguments = (
        Arg("--reason", help="why, for the people stopped and the audit (at most 1000 characters)"),
        Arg("--lift", action="store_true", help="lift the stop that holds for this scope"),
    )
    output = returns_object(*STOP_KEYS, schema="StopView")

    def configure(self, parser: argparse.ArgumentParser) -> None:
        scope = parser.add_mutually_exclusive_group(required=True)
        for arg in SCOPES:
            scope.add_argument(*arg.flags, **arg.options)
        super().configure(parser)

    def run(self, ctx: HubContext) -> Result:
        stops, body = AutonomyStops(ctx.hub), stop_body(ctx.args)
        view = stops.lift(body) if ctx.args.lift else stops.stop(body)
        return Result(view, Text(*stop_lines(view)))


STOP = Stop()
