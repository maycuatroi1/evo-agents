"""``evo-agents hub run-cause restore``: take back the cause a core plugin gave a failed run."""

from __future__ import annotations

from evo_agents.clikit import Arg, Result, Text, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext, ProjectResource

CAUSE_RESTORED = ("run_id", "failure_cause", "was")


class RunCauses(ProjectResource):
    collection = "runs"

    def restore(self, run: int) -> dict:
        return self.call("POST", run, "cause", "restore", body={})


class RunCause(HubCommand):
    name = "run-cause"
    help = "take back the cause a core plugin gave a failed run (the writer role)"
    arguments = (
        Arg("action", choices=["restore"], help="restore the cause the hub had guessed"),
        Arg("run", type=int, metavar="RUN", help="the run's id"),
        Arg("--project", required=True, help="project name on the hub"),
    )
    output = returns_object(*CAUSE_RESTORED, schema="CauseRestored")

    def run(self, ctx: HubContext) -> Result:
        found = RunCauses.of(ctx).restore(ctx.args.run)
        said = f"run {found['run_id']} has the cause {found['failure_cause']} again; a plugin had set {found['was']}"
        return Result(found, Text(said))


RUN_CAUSE = RunCause()
