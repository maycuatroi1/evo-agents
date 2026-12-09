"""``evo-agents hub mcp``: the stdio MCP server every runtime starts, proxying to the hub."""

from __future__ import annotations

import argparse
import sys

from evo_agents.clikit import Arg, Command, Context, Result
from evo_agents.hub.mcp import proxy as mcp_proxy
from evo_agents.hub.memory.core import AGENT_SINK


class Mcp(Command[Context]):
    name = "mcp"
    help = "MCP server over stdio for any runtime, answered by the hub's /mcp with this machine's token"
    arguments = (
        Arg("--project", help="project name or harness path (default: the project of the working directory)"),
        Arg("--sink", default=AGENT_SINK, help=f"sink whose clearance applies (default: {AGENT_SINK})"),
    )

    def context(self, args: argparse.Namespace) -> Context:
        return Context(args)

    def run(self, ctx: Context) -> Result:
        status = mcp_proxy.serve(ctx.args.project, ctx.args.sink, sys.stdin.buffer, sys.stdout.buffer)
        return Result(None, status=status)


MCP = Mcp()
