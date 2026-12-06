"""``evo-agents kg hook post-search``: send the lines a Grep matched to the hub's grep-links route and print its answer.

Never changes the search result or blocks the session; the exit status is always 0."""

from __future__ import annotations

import argparse
import json
import sys
import time

from evo_agents.hub import client
from evo_agents.hub.api import route
from evo_agents.kg import post_search

QUIET = (401, 403, 404, 409)


def ask(project: str, body: dict, deadline: float) -> list[str]:
    left = deadline - time.monotonic()
    if left <= 0:
        raise post_search.Timeout
    try:
        credentials = client.load_credentials()
    except client.NotSignedIn:
        return []
    hub = client.Hub(credentials.url, credentials.token, timeout=left)
    try:
        answer = hub.call("POST", route("kg", project, "grep-links"), body, timeout=left)
    except client.Unreachable:
        if time.monotonic() >= deadline:
            raise post_search.Timeout from None
        return []
    except client.HubError as exc:
        if exc.status in QUIET:
            return []
        raise
    lines = answer.get("lines") if isinstance(answer, dict) else None
    return [line for line in lines if isinstance(line, str)] if isinstance(lines, list) else []


def note(stdin_text: str, only: str | None = None, sink: str = post_search.SINK, env=None) -> str | None:
    return post_search.post_search(stdin_text, ask, only=only, sink=sink, env=env)


def run(args) -> int:
    try:
        found = note(sys.stdin.read(), only=args.only, sink=args.sink)
    except post_search.Timeout:
        print(f"evo-kg post-search hook skipped: out of time after {post_search.BUDGET:g}s", file=sys.stderr)
        return 0
    except Exception as exc:  # a hook must never break the session
        print(f"evo-kg post-search hook skipped: {type(exc).__name__}", file=sys.stderr)
        return 0
    if found:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": found}}))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="evo-agents kg hook post-search",
        description="PostToolUse: what the graph links to a Grep, rg or grep match",
    )
    post_search.add_arguments(parser)
    return run(parser.parse_args(argv))
