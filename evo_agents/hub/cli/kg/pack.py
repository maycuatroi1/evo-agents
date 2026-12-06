"""``evo-agents hub kg pack``: write the file of a project's graph that the api maps, from the hub's tables."""

from __future__ import annotations

import asyncio

from evo_agents.clikit import Arg, Context, Result, Text, returns_object
from evo_agents.hub.cli import DATA_DIR, DSN, EXIT_FAILED, MissingExtra, Refused, ServerCommand, config


class KgPack(ServerCommand):
    name = "pack"
    help = (
        "write the file of a project's graph the api maps, from Postgres, on the hub's own host (needs the hub-server "
        "extra): when the file of the head is missing or of another FORMAT_VERSION"
    )
    arguments = (
        Arg("--project", required=True, help="project name on this hub"),
        DSN,
        DATA_DIR,
        Arg("--again", action="store_true", help="write the file even when one of this format is there"),
        Arg("--branch", help="write the file of this draft branch of the graph: main with its operations applied"),
    )
    output = returns_object("project_id", "content_hash", "path", "bytes", "written", "seconds", "pruned")

    def run(self, ctx: Context) -> Result:
        settings = config(ctx.args)
        try:
            from evo_agents.hub.kg.store.branches import BranchError
            from evo_agents.hub.kg.store.files import UnknownProject, pack_project
        except ImportError as exc:
            raise MissingExtra(exc) from exc
        try:
            packed = asyncio.run(pack_project(settings, ctx.args.project, again=ctx.args.again, branch=ctx.args.branch))
        except (UnknownProject, BranchError) as exc:
            raise Refused(str(exc)) from exc
        if packed is None:
            raise Refused(f"project {ctx.args.project} has no graph on this hub yet", EXIT_FAILED)
        state = "written" if packed.written else "already there"
        return Result(packed.to_json(), Text(f"{packed.path}\t{packed.bytes} bytes\t{state}\t{packed.seconds} s"))


KG_PACK = KgPack()
