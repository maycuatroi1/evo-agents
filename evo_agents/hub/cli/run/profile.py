"""``evo-agents hub run profile``: move a queued run to another agent profile."""

from __future__ import annotations

from evo_agents.clikit import Arg, Result, Text
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.run.keys import RUN_OUTPUT
from evo_agents.hub.cli.run.options import RUN_ID
from evo_agents.hub.cli.run.resources import Runs


class RunProfile(HubCommand):
    name = "profile"
    help = "move a queued run to another agent profile, checked as a dispatch checks it (the writer role)"
    arguments = (
        RUN_ID,
        PROJECT,
        Arg("profile", metavar="PROFILE", help="the agent's handle, with or without @ (`evo-agents hub agent list`)"),
    )
    output = RUN_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        run = Runs.of(ctx).profile(ctx.args.run, ctx.args.profile.removeprefix("@"))
        return Result(run, Text(f"Run #{run['id']} is {run['state']} under agent @{run['profile']}."))
