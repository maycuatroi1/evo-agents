"""The base of the hub's class commands: their context, their failures and the gateways to the hub's routes."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from functools import cached_property

from evo_agents.clikit import Arg, Command, Context
from evo_agents.hub.api import HubRoutes as HubRoutes
from evo_agents.hub.api import ProjectResource as ProjectResource
from evo_agents.hub.client import EXIT_FAILED as EXIT_FAILED
from evo_agents.hub.client import Credentials, Hub, HubError, exit_status
from evo_agents.hub.client import signed_in as signed_in
from evo_agents.hub.mirror import harness_project, harness_root

PROJECT_HELP = "hub project (default: hub.project in the harness.yaml around the current directory)"
PROJECT = Arg("--project", help=PROJECT_HELP)
NO_PROJECT = "which project? pass --project, or run this inside a harness whose harness.yaml has hub.project"


def call_object(hub: Hub, method: str, path: str, body: dict | None = None) -> dict:
    found = hub.call(method, path, body)
    if not isinstance(found, dict):
        raise HubError(f"the hub answered {method} {path} with no JSON object")
    return found


def when(value: str | None) -> str:
    if not value:
        return "-"
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%d %H:%M")


def project_of(args: argparse.Namespace) -> str:
    if getattr(args, "project", None):
        return args.project
    try:
        root = harness_root(None)
    except HubError:
        raise HubError(NO_PROJECT) from None
    return harness_project(root)


class HubContext(Context):
    @cached_property
    def session(self) -> tuple[Hub, Credentials]:
        return signed_in()

    @property
    def hub(self) -> Hub:
        return self.session[0]

    @property
    def credentials(self) -> Credentials:
        return self.session[1]

    @cached_property
    def project(self) -> str:
        return project_of(self.args)

    def with_project(self) -> str:
        return f" --project {self.project}" if getattr(self.args, "project", None) else ""


class HubCommand(Command[HubContext]):
    def context(self, args: argparse.Namespace) -> HubContext:
        return HubContext(args)

    def failed(self, exc: Exception) -> int | None:
        if not isinstance(exc, HubError):
            return None
        print(f"error: {exc}", file=sys.stderr)
        return exit_status(exc)
