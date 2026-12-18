"""``evo-agents hub account check``: which account a new run would get for a variable, and why, step by step."""

from __future__ import annotations

from evo_agents.clikit import Arg, Result, Table, Text, Views, returns_object
from evo_agents.hub.api.resource import ProjectResource
from evo_agents.hub.cli.base import HubCommand, HubContext

CHECK_KEYS = ("project", "env_var", "agent", "worker", "account", "how", "reason", "waits_until", "steps")


class AccessChecks(ProjectResource):
    collection = "access-check"

    def check(self, body: dict) -> dict:
        return self.call("POST", body=body)


def check_body(args) -> dict:
    body = {"env_var": args.var}
    if args.agent is not None:
        body["agent"] = args.agent.removeprefix("@")
    if args.worker is not None:
        body["worker"] = args.worker
    return body


def check_view(found: dict) -> Views:
    head = f"{found['env_var']} for a run of @{found['agent']}"
    if found.get("worker"):
        head += f" on worker {found['worker']}"
    taken = found["account"] or "no account"
    rows = [(step["step"], step["result"], step["reason"]) for step in found["steps"]]
    return Views(Text(f"{head}: {taken}", f"  {found['reason']}"), Table(("STEP", "RESULT", "REASON"), rows))


class AccountCheck(HubCommand):
    name = "check"
    help = "which account a run dispatched now would get for a variable, or why none; nothing is leased or recorded"
    arguments = (
        Arg("project", metavar="PROJECT", help="the project's name on the hub"),
        Arg("--var", required=True, metavar="VAR", help="the environment variable, such as CLAUDE_CODE_OAUTH_TOKEN"),
        Arg("--agent", metavar="HANDLE", help="a run of this agent; default the project's default agent"),
        Arg("--worker", metavar="NAME", help="a run pinned to this worker of yours or shared in the project"),
    )
    output = returns_object(*CHECK_KEYS, schema="AccessCheck")

    def run(self, ctx: HubContext) -> Result:
        found = AccessChecks(ctx.hub, ctx.args.project).check(check_body(ctx.args))
        return Result(found, check_view(found))


ACCOUNT_CHECK = AccountCheck()
