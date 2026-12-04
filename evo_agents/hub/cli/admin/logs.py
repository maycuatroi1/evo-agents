"""``evo-agents hub admin logs --service S [--since 72h] [--grep TEXT] [--limit N]``: the newest lines of a hub
service's log files, secrets masked (``evo_agents.hub.server.hub_admin.routes.admin``, GET /v1/admin/logs). Each
read adds an audit row. The lines print as written, oldest first; ``--json`` prints the hub's answer. Standard library
only, like the rest of the client.
"""

from __future__ import annotations

import sys

from evo_agents.clikit import Arg, Result, Text, returns_object
from evo_agents.hub.cli.admin.resources import HubAdmin
from evo_agents.hub.cli.base import HubCommand, HubContext

SERVICES = ("api", "worker", "worker-kg", "deliver", "plugins")  # evo_agents.hub.log_files.SERVICES


class AdminLogs(HubCommand):
    name = "logs"
    help = "the newest lines a hub service logged, kept across recreated containers"
    arguments = (
        Arg("--service", required=True, choices=SERVICES),
        Arg("--since", default="72h", help="how far back: 30m, 72h or 7d, at most 14d (default: 72h)"),
        Arg("--grep", help="keep the lines holding this text, any case"),
        Arg(
            "--limit",
            type=int,
            default=1000,
            metavar="N",
            help="the newest N lines at most (default 1000, at most 10000)",
        ),
    )
    output = returns_object("lines", "truncated", schema="LogLines")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        answer = HubAdmin(ctx.hub).logs(args.service, args.since, args.grep, args.limit)
        if answer["truncated"] and not getattr(args, "json", False):
            print(f"older lines left out: --limit {args.limit} reached", file=sys.stderr)
        return Result(answer, Text(*(line["text"] for line in answer["lines"])))


LOGS = AdminLogs()
