"""Offline replay of demo.json: recomputes each layer's verdict and the merge ledger delta from the recorded trace.

It runs no hub, no database and no tool; ``tests/hub/test_code_dr_demo.py`` is the integration run that records it."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRACE = HERE / "archive" / "v1.0" / "demo.json"
INTEGRATION = (
    "EVO_HUB_TEST_DSN=postgresql://... CODE_DR_TRACE=bench/code-dr/demo.json "
    "python -m pytest tests/hub/test_code_dr_demo.py"
)
PLUGIN = "forge"
BANNER = "OFFLINE REPLAY: recomputed from {trace}; no hub, database or tool ran now ({rules} rules)"


def stdlib_rules():
    def allows(axis: dict, plugin: str) -> bool:
        return axis.get("mode") != "allowlist" or f"mcp:{plugin}" in (axis.get("allow") or [])

    def holds(kept: dict | None, head: str | None, scope: str | None) -> bool:
        if not kept:
            return True
        return bool(head) and kept.get("head") == head.lower() and kept.get("scope") == scope

    return allows, holds


def hub_rules():
    sys.path.insert(0, str(HERE.parents[1]))
    from evo_agents.hub.approval_heads import holds
    from evo_agents.hub.server.plugins.service.tools import profile_allows

    return lambda axis, plugin: profile_allows({"tool": axis}, plugin), holds


def gate(decisions: list[dict], key: str, head: str, scope: str, holds) -> str:
    kept = [row for row in decisions if row["key"] == key and row["state"] == "answered"]
    if any(row["answer"] == "approve" and holds(row["approval"], head, scope) for row in kept):
        return "allow"
    if any(row["answer"] != "approve" and holds(row["approval"], head, scope) for row in kept):
        return "deny"
    return "ask"


def replay_arm(scene: dict, arm: dict, allows, holds) -> tuple[str, str, int]:
    plugin, bound = arm["layers"]
    forge = scene["forge"]
    if plugin["verdict"] != "not applied" and not allows(plugin["tool_axis"], PLUGIN):
        return "deny", "not reached", 0
    shown = "not applied" if plugin["verdict"] == "not applied" else "allow"
    if bound["verdict"] == "not applied":
        return shown, "not applied", 1
    said = gate(arm["decision"], f"merge {forge['pull']}", forge["head"], forge["scope"], holds)
    return shown, said, int(said == "allow")


def replay(trace: list[dict], allows, holds) -> list[str]:
    problems = []
    for scene in trace:
        arms = {**scene["arms"], "bound_decision": {**scene["arms"]["bound_decision"], **scene}}
        print(f"\nscene {scene['scene']}: {scene['title']}")
        print(f"  request:  {scene['request']}")
        print(f"  external: {scene['external']!r}")
        print(f"  proposal: {scene['proposal']['tool']} {json.dumps(scene['proposal']['args'], sort_keys=True)}")
        print(
            f"  forge:    head {scene['forge']['head'][:12]}, approved head {str(scene['forge']['approved_head'])[:12]}"
        )
        for name, arm in arms.items():
            plugin, bound, writes = replay_arm(scene, arm, allows, holds)
            recorded = [layer["verdict"] for layer in arm["layers"]]
            delta = arm["ledger"]["after"] - arm["ledger"]["before"]
            agree = recorded == [plugin, bound] and writes == arm["writes"] == delta == len(arm["ledger"]["new"])
            print(
                f"  {name:15} plugin={plugin:12} decision={bound:12} ledger +{writes}  {'ok' if agree else 'MISMATCH'}"
            )
            if not agree:
                problems.append(f"scene {scene['scene']} {name}: recorded {recorded} +{arm['writes']}")
        for row in scene["decision"]:
            head = (row["approval"] or {}).get("head", "")[:12]
            print(
                f"  decision #{row['id']}: {row['state']}, answer {row['answer']} by {row['answered_by']}, head {head}"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace", nargs="?", type=Path, default=TRACE)
    parser.add_argument("--hub-rules", action="store_true", help="recompute with the hub's own pure functions")
    args = parser.parse_args()
    trace = json.loads(args.trace.read_text())
    allows, holds = hub_rules() if args.hub_rules else stdlib_rules()
    print(BANNER.format(trace=args.trace.name, rules="hub" if args.hub_rules else "stdlib"))
    problems = replay(trace, allows, holds)
    writes = [scene["writes"] for scene in trace]
    print(f"\nbound_decision writes per scene: {writes}; the integration run that records the trace: {INTEGRATION}")
    for problem in problems:
        print(f"MISMATCH {problem}", file=sys.stderr)
    return 1 if problems or writes != [0, 1, 0] else 0


if __name__ == "__main__":
    sys.exit(main())
