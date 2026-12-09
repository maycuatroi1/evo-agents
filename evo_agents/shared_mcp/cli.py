"""``evo-agents mcp``: the shared MCP server of this machine, which every session's ``kg serve`` and ``hub mcp`` reach."""

from __future__ import annotations

import argparse
import time

from evo_agents.clikit import Arg, Command, Context, Group, Result, Text, returns_object
from evo_agents.shared_mcp import server, shim


class McpCommand(Command[Context]):
    def context(self, args: argparse.Namespace) -> Context:
        return Context(args)


class McpServe(McpCommand):
    name = "serve"
    help = "run the shared MCP server in the foreground (the first session that needs it starts it)"
    arguments = (
        Arg("--idle", type=float, default=server.IDLE_SECONDS, help="seconds without a session before it stops"),
    )

    def run(self, ctx: Context) -> Result:
        return Result(None, status=server.SharedServer(idle_seconds=ctx.args.idle).serve())


class McpStatus(McpCommand):
    name = "status"
    help = "whether the shared MCP server runs, and the sessions it serves"
    output = returns_object("running", "socket", "pid", "version", "sessions")

    def run(self, ctx: Context) -> Result:
        path = shim.socket_path()
        found = server.ask(path, "status")
        if found is None:
            data = {"running": False, "socket": str(path), "pid": None, "version": None, "sessions": []}
            return Result(data, Text(f"no shared MCP server answers on {path}"))
        data = {"running": True, **{key: found.get(key) for key in ("socket", "pid", "version", "sessions")}}
        lines = [f"pid {data['pid']}, evo-agents {data['version']}, {len(data['sessions'])} session(s) on {path}"]
        for session in data["sessions"]:
            since = time.strftime("%Y-%m-%d %H:%M", time.localtime(session.get("since") or 0))
            lines.append(f"  {session.get('kind'):<4} {since}  {session.get('session') or '-'}  {session.get('cwd')}")
        return Result(data, Text(*lines))


class McpStop(McpCommand):
    name = "stop"
    help = "stop the shared MCP server; the sessions it served start a new one and go on"
    output = returns_object("stopped")

    def run(self, ctx: Context) -> Result:
        path = shim.socket_path()
        stopped = server.ask(path, "stop") is not None
        text = f"asked the shared MCP server on {path} to stop" if stopped else f"no shared MCP server on {path}"
        return Result({"stopped": stopped}, Text(text))


def tree() -> Group:
    return Group(
        "mcp",
        "the shared MCP server that serves kg serve and hub mcp for every session of this machine",
        (McpServe(), McpStatus(), McpStop()),
    )
