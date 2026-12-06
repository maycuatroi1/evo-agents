"""``evo-agents hub run priority``: change the priority of a queued run."""

from __future__ import annotations

from evo_agents.clikit import Arg, Result, Text
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.run.keys import RUN_OUTPUT
from evo_agents.hub.cli.run.options import RUN_ID
from evo_agents.hub.cli.run.resources import Runs
from evo_agents.hub.runs.core import PRIORITIES


class RunPriority(HubCommand):
    name = "priority"
    help = "change the priority of a queued run, which a worker claims its queued runs by (the writer role)"
    arguments = (
        RUN_ID,
        PROJECT,
        Arg("level", metavar="LEVEL", choices=PRIORITIES, help=f"one of {', '.join(PRIORITIES)}"),
    )
    output = RUN_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        run = Runs.of(ctx).priority(ctx.args.run, ctx.args.level)
        return Result(run, Text(f"Run #{run['id']} is {run['state']} with priority {run['priority']}."))
