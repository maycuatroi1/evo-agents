"""``evo-agents hub kg query`` and ``evo-agents hub kg impact``: call kg_* tools on the hub from the shell."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from evo_agents.clikit import Arg, Result, Text, UsageError, returns_map
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.kg.resources import SINK, KgTools
from evo_agents.hub.client import HubError
from evo_agents.kg.tools import IMPACT_LIMIT, IMPACT_MAX_LIMIT

QUERY_TOOLS = ("kg_search", "kg_context", "kg_node", "kg_impact", "kg_path", "kg_status", "kg_more")
FIRST_ARG = {"kg_node": "id", "kg_impact": "id", "kg_path": "from", "kg_more": "handle"}
GRAPH = Arg("--graph", metavar="NAME", help="only nodes and edges of this named graph (default: every source)")
BRANCH = Arg("--branch", metavar="NAME", help="read this draft branch of the graph (default: main)")


def resolve_tool(tool: str, text: str | None) -> tuple[str, str | None]:
    if tool in QUERY_TOOLS:
        return tool, text
    prefixed = f"kg_{tool}"
    if prefixed in QUERY_TOOLS:
        return prefixed, text
    if text is None:
        return "kg_search", tool
    choices = ", ".join(QUERY_TOOLS)
    raise UsageError(f"unknown tool {tool!r} (choose from {choices}, or short names like search, impact)")


def parse_extra_args(pairs: list[str] | None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            raise UsageError(f"--arg takes KEY=VALUE, not {pair!r}")
        try:
            params[key.strip()] = json.loads(value)
        except json.JSONDecodeError:
            params[key.strip()] = value
    return params


def read_diff(source: str) -> str:
    try:
        return sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise HubError(f"cannot read diff {source}: {exc.strerror or exc}") from None


def tool_result(found: dict) -> Result:
    text = Text(*(block.get("text", "") for block in found.get("content", [])))
    data = found.get("structuredContent")
    return Result(data if isinstance(data, dict) else found, text, 1 if found.get("isError") else 0)


class KgHubQuery(HubCommand):
    name = "query"
    help = "call a kg_* tool on the hub (search, context, node, impact, path, status, more)"
    arguments = (
        PROJECT,
        Arg(
            "tool",
            metavar="TOOL",
            help=f"one of {', '.join(QUERY_TOOLS)}, or short name (search, impact...); alone, any word searches",
        ),
        Arg("text", nargs="?", metavar="TEXT", help="query, node id (kg_path: from) or handle"),
        Arg("--arg", action="append", metavar="KEY=VALUE", help="extra tool argument key=value (JSON values allowed)"),
        SINK,
        GRAPH,
        BRANCH,
    )
    output = returns_map()

    def check(self, args) -> None:
        resolve_tool(args.tool, args.text)
        parse_extra_args(args.arg)

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        tool, text = resolve_tool(args.tool, args.text)
        params = parse_extra_args(args.arg)
        if text is not None:
            params.setdefault(FIRST_ARG.get(tool, "query"), text)
        if args.graph:
            params["graph"] = args.graph
        if args.branch:
            params["branch"] = args.branch
        return tool_result(KgTools.of(ctx).invoke(tool, params, args.sink))


class KgHubImpact(HubCommand):
    name = "impact"
    help = "what depends on node ids, repo:path files or a diff, from the hub's graph"
    arguments = (
        PROJECT,
        Arg("targets", nargs="*", metavar="TARGET", help="node ids or repo:path files to check"),
        Arg("--path", action="append", metavar="PATH", help="file path to check: repo:path or bare path (repeatable)"),
        Arg("--diff", metavar="FILE", help="unified diff file, or - for stdin"),
        Arg("--depth", type=int, choices=range(1, 4), default=2, help="hops to walk back (1 to 3, default 2)"),
        Arg(
            "--limit",
            type=int,
            choices=range(1, IMPACT_MAX_LIMIT + 1),
            default=IMPACT_LIMIT,
            help=f"dependents listed per hop (1 to {IMPACT_MAX_LIMIT}, default {IMPACT_LIMIT})",
        ),
        GRAPH,
        BRANCH,
        Arg("--deprecated", action="store_true", help="also show nodes and edges a decision deprecated"),
        SINK,
    )
    output = returns_map()

    def check(self, args) -> None:
        if not args.targets and not args.path and not args.diff:
            raise UsageError("give one or more node ids or repo:path targets, --path, or --diff")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        params: dict[str, Any] = {"depth": args.depth, "limit": args.limit}
        if args.targets:
            params["ids"] = list(args.targets)
        if args.path:
            params["paths"] = list(args.path)
        if args.diff:
            params["diff"] = read_diff(args.diff)
        if args.graph:
            params["graph"] = args.graph
        if args.branch:
            params["branch"] = args.branch
        if args.deprecated:
            params["deprecated"] = True
        return tool_result(KgTools.of(ctx).invoke("kg_impact", params, args.sink))


QUERY = KgHubQuery()
IMPACT = KgHubImpact()
NODES = (QUERY, IMPACT)
