"""``evo-agents hub run profile RUN PROFILE``, for ``evo_agents.hub.cli.run``: move a queued run of the project to
another agent profile, a writer of it (POST /v1/projects/{p}/runs/{id}/profile). The hub checks the profile as a
dispatch that names it, and places the run on that agent's pool; a run a worker holds already does not move. The run's
log and the audit say who moved it. A refusal (403 below writer, 404, 409 for a run no longer queued, 422 for a
profile that refuses the run) prints the hub's reason and exits 1. Standard library only, like the rest of the client.
"""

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
