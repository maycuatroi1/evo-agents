"""``evo-agents hub registry pull``: write this machine's harness registry from the hub."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.clikit import Arg, Group, Result, Table, Text, Views, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext

if TYPE_CHECKING:
    from evo_agents.hub.registry import PullResult

COLUMNS = ("STATUS", "CLUSTER", "PROJECT", "ROOT")


def pulled_view(result: PullResult) -> Views:
    if not result.changed:
        said = f"{result.registry} already holds every hub project you see; nothing written."
    elif result.backup:
        said = f"Wrote {result.registry}; the previous version is saved as {result.backup}."
    else:
        said = f"Wrote {result.registry}, which did not exist before."
    rows = [
        (c["status"], c["name"], c["project"], c["root"] + ("" if c["present"] else "  (not on this machine)"))
        for c in result.clusters
    ]
    return Views(Text(said), Table(COLUMNS, rows), Text(*(f"skipped {skipped}" for skipped in result.skipped)))


class RegistryPull(HubCommand):
    name = "pull"
    help = (
        "write the cluster of every hub project you see into the registry; other clusters stay as they are, "
        "and the previous file is kept as registry.json.bak.<timestamp>"
    )
    arguments = (
        Arg("--workspace", help="where the harnesses and repos live here (default: each project's, such as ~/github)"),
        Arg("--registry", help="the registry file (default: ~/.claude/harness/registry.json)"),
    )
    output = returns_object("registry", "backup", "clusters", "skipped")

    def run(self, ctx: HubContext) -> Result:
        from evo_agents.hub.registry import pull  # the harness loader, imported only when the command runs

        args = ctx.args
        workspace = Path(args.workspace).expanduser().resolve() if args.workspace else None
        registry = Path(args.registry).expanduser() if args.registry else None
        result = pull(ctx.hub, registry, workspace)
        return Result(result.as_json(), pulled_view(result))


REGISTRY = Group("registry", "the harness registry of this machine", [RegistryPull()])
