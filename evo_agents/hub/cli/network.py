"""``evo-agents hub project network list|set|delete``: the networks of a project (plan workers-know-their-networks),
over /v1/projects/{p}/networks.

A network is a name and the host:port targets a worker's daemon probes with a TCP connection; a worker that reached
every target in a probe at most five minutes old has the label net=<name>. ``list`` prints them, for any member of the
project. ``set NAME --target HOST:PORT ...`` writes one whole, new or not, and ``--default`` says every run of the
project needs it; ``delete NAME`` deletes one. Both need the admin role on the project.

Every command finds its project with ``--project``, or in the harness.yaml (``hub.project``) of the harness around the
current directory. ``--json`` prints what the hub answered. The commands are classes of ``evo_agents.clikit``
(docs/structure.md, section Command classes): :class:`Networks` is the gateway to the routes.
"""

from __future__ import annotations

from typing import ClassVar

from evo_agents.clikit import Arg, Group, Result, Table, Text
from evo_agents.clikit.json_output import returns_object
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext, ProjectResource, when

# The keys of the hub's answers these commands print with --json (the contract, `evo-agents hub contract print`).
NETWORK_KEYS = ("name", "targets", "default", "label", "updated_by", "updated_at")
NAME = Arg("name", metavar="NAME", help="the network: a-z, 0-9, '.', '_', '-', at most 40 characters")


class Networks(ProjectResource):
    """The networks of a project: /v1/projects/{p}/networks."""

    collection = "networks"

    def list(self) -> dict:
        return self.call("GET")

    def put(self, name: str, targets: list[str], default: bool) -> dict:
        return self.call("PUT", name, body={"targets": targets, "default": default})

    def delete(self, name: str) -> dict:
        return self.call("DELETE", name)


class NetworkList(HubCommand):
    name = "list"
    help = "the networks of the project, with their targets and the label a worker that reaches one has"
    arguments = (PROJECT,)
    output = returns_object("project", "networks", "can_change", schema="NetworksOut")
    columns: ClassVar[tuple[str, ...]] = ("NAME", "DEFAULT", "TARGETS", "LABEL", "UPDATED (UTC)", "BY")

    def run(self, ctx: HubContext) -> Result:
        found = Networks.of(ctx).list()
        empty = f"Project {found['project']} has no network: `evo-agents hub project network set NAME --target H:P`."
        rows = [self.row(network) for network in found["networks"]]
        return Result(found, Table(self.columns, rows, empty))

    @staticmethod
    def row(network: dict) -> tuple:
        return (
            network["name"],
            "yes" if network["default"] else "no",
            ", ".join(network["targets"]),
            network["label"],
            when(network["updated_at"]),
            network["updated_by"] or "-",
        )


class NetworkSet(HubCommand):
    name = "set"
    help = "write a network of the project whole, new or not (the admin role on the project)"
    arguments = (
        NAME,
        Arg(
            "--target",
            dest="targets",
            action="append",
            required=True,
            metavar="HOST:PORT",
            help="a host:port the daemon connects to with TCP; give it once a target, at most 20",
        ),
        Arg("--default", action="store_true", help="every run of the project needs the network"),
        PROJECT,
    )
    output = returns_object(*NETWORK_KEYS, schema="NetworkOut")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        network = Networks.of(ctx).put(args.name, args.targets, args.default)
        needed = ", needed by every run" if network["default"] else ""
        return Result(
            network,
            Text(
                f"Network {network['name']} of project {ctx.project}: {', '.join(network['targets'])}{needed}.",
                f"A worker that reaches every target has the label {network['label']}.",
            ),
        )


class NetworkDelete(HubCommand):
    name = "delete"
    help = "delete a network of the project (the admin role on the project)"
    arguments = (NAME, PROJECT)
    output = returns_object("project", "deleted", schema="NetworkDeleted")

    def run(self, ctx: HubContext) -> Result:
        gone = Networks.of(ctx).delete(ctx.args.name)
        return Result(gone, Text(f"Deleted network {gone['deleted']} of project {gone['project']}."))


NETWORK = Group(
    "network",
    "the networks of a project: the host:port targets a worker must reach for the label net=<name>",
    [NetworkList(), NetworkSet(), NetworkDelete()],
)
