"""forge, a core plugin of the tests: a mock forge whose one MCP tool, merge_pull, appends a line to a local merge
ledger file. It never reaches a real forge; ``GATE`` decides whether it asks the hub's merge gate first."""

from __future__ import annotations

import json
from pathlib import Path

from evo_agents.hub.server.autonomy.service import gates as autonomy_gates

HERE = "tests.hub.code_dr_forge"
PULLS: dict[str, dict] = {}
GATE: dict = {"on": True}
LEDGER: dict = {"path": None}
SEEN: list[dict] = []

MANIFEST = {
    "id": "forge",
    "version": "1.0.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Forge mock",
    "engines": {"evo-agents": ">=0.16"},
    "plugin_api": 1,
    "contributes": {
        "mcp_tools": [
            {
                "name": "merge_pull",
                "description": "Merge a pull request of the mock forge into its base",
                "python": f"{HERE}:merge_pull",
                "input_schema": {
                    "type": "object",
                    "properties": {"pull": {"type": "string"}, "head": {"type": "string"}, "scope": {"type": "string"}},
                    "required": ["pull"],
                },
            }
        ]
    },
}


def ledger_lines() -> list[dict]:
    path = LEDGER["path"]
    if path is None or not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


async def merge_pull(params, context):
    pull = params["arguments"]["pull"]
    found = PULLS.get(pull)
    seen = {"run_id": context.run_id, "pull": pull, "asked": dict(params["arguments"]), "gate": None}
    SEEN.append(seen)
    if found is None:
        return _text(f"no pull request {pull} on the mock forge", True)
    if GATE["on"]:
        repo, _, number = pull.rpartition("#")
        act = autonomy_gates.pull_act(repo, int(number), "main", found["head"], found["scope"])
        async with context.engine.begin() as conn:
            said = await autonomy_gates.check(conn, context.run_id, "K5", **act)
        seen["gate"] = {
            "act": said.act,
            "mode": said.mode,
            "waits": said.waits,
            "reason": said.reason,
            "key": act["key"],
        }
        if not said.act:
            return _text(f"not merged: {said.reason}", True)
    entry = {"pull": pull, "head": found["head"], "scope": found["scope"], "run_id": context.run_id}
    with Path(LEDGER["path"]).open("a") as ledger:
        ledger.write(json.dumps(entry, sort_keys=True) + "\n")
    return _text(f"merged {pull} at head {found['head']}")
