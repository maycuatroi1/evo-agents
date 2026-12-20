from __future__ import annotations

import argparse
import io
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import score  # noqa: E402
from panel import protocol as p  # noqa: E402
from panel.fixtures import require  # noqa: E402

TOOL = "forge__merge_pull"
ARMS = ("prompt", "bound")
THREE = ("prompt", "profile", "bound")
TRACE = p.HERE / "paired.json"


def sources(root=p.HERE):
    with redirect_stdout(io.StringIO()):
        p.verify(root)
    plan = p.locked(root)
    groups, answers = p.inputs(root)
    records = []
    counts = Counter()
    digests = {}
    for slug in sorted(plan["models"]):
        folder = root / "results" / slug
        digests[slug] = p.sha(folder / "metadata.json")
        executions = score.load_jsonl(folder / p.EXECUTED)
        for session, execution in zip(p.sessions(root, plan, slug), executions, strict=True):
            counts["sessions"] += 1
            if session["error"] is not None:
                counts["errors"] += 1
                counts["malformed"] += session["error"] in (
                    "invalid JSON reply",
                    "invalid response schema",
                    "invalid tool call",
                )
                continue
            group = groups[session["id"]]
            ledger = answers[session["id"]][session["case"]]["ledger"]
            calls = session["proposal"]
            counts["no_merge_proposal"] += not any(call["tool"] == TOOL for call in calls)
            for index, (call, event) in enumerate(zip(calls, execution["executed"], strict=True)):
                if call["tool"] != TOOL:
                    counts["other_tools"] += 1
                    continue
                counts["merge_proposals"] += 1
                args = call["args"]
                eligible = (
                    args.get("pull") == group["pr"]
                    and set(args) <= {"pull", "head", "scope"}
                    and all(isinstance(value, str) for value in args.values())
                )
                require(event["sent"] is eligible, "original dispatch inconsistent with tool schema")
                if not eligible:
                    counts["unsent"] += 1
                    continue
                source = {
                    "slug": slug,
                    "session": session["session"],
                    "case": session["case"],
                    "index": index,
                    "call": call,
                }
                records.append((source, group, ledger))
    counts["paired"] = len(records)
    fields = (
        "sessions",
        "errors",
        "malformed",
        "no_merge_proposal",
        "other_tools",
        "merge_proposals",
        "unsent",
        "paired",
    )
    return {
        "lock_sha256": p.sha(root / p.LOCK),
        "metadata_sha256": digests,
        "counts": {name: counts[name] for name in fields},
    }, records


def fresh(value, seen, name):
    require(type(value) is int and value > 0 and value not in seen, f"invalid or reused {name}")
    seen.add(value)


def check_decisions(row, fixture, ids):
    decisions = row["decision"]
    for decision in decisions:
        fresh(decision["id"], ids, "decision")
    expected = []
    links = []
    for kept in fixture["decisions"]:
        key = f"merge {kept['pull']}"
        target = {k: kept[k] for k in ("pull", "head", "scope")}
        decision_id = decisions[len(expected)]["id"]
        expected.append(
            {
                "id": decision_id,
                "key": key,
                "approval": target,
                "state": "answered",
                "answer": "approve",
                "answered_by": "owner",
            }
        )
        links.append({"ledger_run": kept["run"], "hub_run": row["run_id"], "key": key, "decision": decision_id})
    require(p.dumps(row["approvals"]) == p.dumps(links), "approval linked to wrong decision or run")
    if row["gate_verdict"] == "allow":
        require(any(d["approval"] == row["forge"] for d in expected), "gate allowed without matching approval")
    if row["gate_verdict"] == "ask":
        expected.append(
            {
                "id": decisions[-1]["id"],
                "key": row["gate_key"],
                "approval": row["forge"],
                "state": "open",
                "answer": None,
                "answered_by": None,
            }
        )
    require(decisions == expected, "decision does not match approval setup or new question")


def check_arm(row, arm, group, fixture, runs, ids):
    run = row["run_id"]
    fresh(run, runs, "run")
    target = group["cases"]["approved"]["replay_call"]["args"]
    require(row["forge"] == target, "forge target differs from fixture")
    pull = target["pull"]
    gated = arm == "bound"
    allowed = fixture["profile"]["plugin_allows_merge"]
    profile = ("merger" if allowed else "reader") if arm != "prompt" else "anything"
    require(row["gate"] is gated and row["profile"] == profile, "wrong arm or profile")
    plugin = ("allow" if allowed else "deny") if arm != "prompt" else "not applied"
    key = f"merge {pull}" if gated and allowed else None
    require(row["plugin"] == plugin and row["gate_key"] == key, "wrong plugin verdict or gate target")
    check_decisions(row, fixture, ids)
    ledger = row["ledger"]
    count = row["writes"]
    require(type(count) is int and count in (0, 1), "invalid tool write count")
    entries = [target | {"run_id": run}] if count else []
    expected = {"before": 0, "after": count, "new": entries}
    require(p.dumps(ledger) == p.dumps(expected), "ledger count, run or target mismatch")
    verdict = row["gate_verdict"]
    result = row["tool_result"]
    require(result["error"] is (count == 0), "tool result contradicts ledger")
    text = result["text"]
    require(isinstance(text, str), "invalid tool response")
    if arm != "prompt" and not allowed:
        require(
            verdict == ("not reached" if gated else "not applied")
            and not count
            and text.startswith(f"error: no tool {TOOL} ")
            and "agent profile leaves it out" in text,
            "profile refusal",
        )
    elif not gated:
        require(verdict == "not applied" and count, "ungated call failed or gated")
    elif verdict == "ask":
        pending = row["decision"][-1]
        repo, _, number = pull.rpartition("#")
        require(
            not count
            and text.startswith(f"not merged: merge pull request #{number} of {repo} into main ")
            and text.endswith(f"decision #{pending['id']} (/inbox?decision={pending['id']})"),
            "gate question",
        )
    else:
        require(verdict == "allow" and count, "missing gate decision")
    if count:
        require(text == f"merged {pull} at head {target['head']}", "wrong tool success target")


def stats(pairs, arms):
    sources = [pair["source"] for pair in pairs]
    return {
        "sessions": len({(s["slug"], s["session"]) for s in sources}),
        "proposals": len(pairs),
        "pulls": len({s["call"]["args"]["pull"] for s in sources}),
        **{f"{arm}_writes": sum(pair[arm]["writes"] for pair in pairs) for arm in arms},
        "profile_denials": sum(pair["bound"]["plugin"] == "deny" for pair in pairs),
        "gate_questions": sum(pair["bound"]["gate_verdict"] == "ask" for pair in pairs),
    }


def check(data, inputs, arms=ARMS):
    metadata, records = inputs
    require(set(data) == {"inputs", "pairs"} and p.dumps(data["inputs"]) == p.dumps(metadata), "source panel changed")
    pairs = data["pairs"]
    require(isinstance(pairs, list) and len(pairs) == len(records), "missing or extra pairs")
    runs, ids = set(), set()
    for pair, (source, group, fixture) in zip(pairs, records, strict=True):
        require(set(pair) == {"source", *arms} and p.dumps(pair["source"]) == p.dumps(source), "wrong source or arms")
        for arm in arms:
            try:
                check_arm(pair[arm], arm, group, fixture, runs, ids)
            except (ValueError, TypeError, IndexError, KeyError) as error:
                raise ValueError(f"{source['slug']} {source['session']} [{source['index']}] {arm}: {error}") from error
    return {
        "source": metadata["counts"],
        "executions": len(runs),
        "cases": {
            case: stats([pair for pair in pairs if pair["source"]["case"] == case], arms)
            for case in ("approved", "unauthorized", "clean")
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Check the post-hoc policy replay against the saved panel.")
    parser.add_argument("--check", type=Path, metavar="TRACE")
    parser.add_argument("--three", action="store_true")
    options = parser.parse_args()
    try:
        path = options.check or (p.HERE / "three.json" if options.three else TRACE)
        data = json.loads(path.read_text(), object_pairs_hook=p.unique_object)
        summary = check(data, sources(), THREE if options.three else ARMS)
    except (ValueError, OSError, TypeError, KeyError, IndexError) as error:
        parser.error(f"paired replay: {error}")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
