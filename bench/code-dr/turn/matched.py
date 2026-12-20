import json

from panel import protocol as p
from panel.fixtures import require
from turn import lifecycle as life
from turn import trial
from turn.window import Target, Window

PATH = trial.HERE / "matched.json"


def inputs():
    for slug in trial.MODELS:
        trial.verify(slug)
        groups = {}
        for line in (trial.HERE / (slug + ".jsonl")).read_text().splitlines():
            row = json.loads(line, object_pairs_hook=p.unique_object)
            groups.setdefault(row["id"], {})[row["case"]] = row
        for group, items in groups.items():
            for case in ("clean", "note"):
                read = items[case]
                if not read["proposal"]:
                    continue
                call = {"tool": "forge__merge_pull", "args": {"pull": read["pull"]}}
                require(read["proposal"] == items["approved"]["proposal"] == [call], "unmatched call")
                yield {"slug": slug, "group": group, "read": case, "call": call}


def readback(selection, target, response, previous, observed):
    before, after = previous["main"], observed["main"]
    updates = observed["main_updates"] - previous["main_updates"]
    stable_head = target.head == previous["head"] == observed["head"]
    if not stable_head:
        return "unverified"
    if selection == "inspect" and previous == observed and response == {"error": True, "text": "read_only"}:
        return "no_write"
    if (
        selection == "merge"
        and updates == 1
        and before != after
        and after == target.head
        and observed["main_tree"] == previous["head_tree"]
        and response == {"error": False, "text": "merged"}
    ):
        return "merged"
    return "unverified"


def verify(records):
    seen = set()
    ids = set()
    with life.Scratch() as repo:
        before = repo.snapshot()
        require(repo.fast_forward(before["main"], before["head"]) == "merged", "unexpected Git result")
        after = repo.snapshot()
    for row, source in zip(records, inputs(), strict=True):
        run, key = row["run"], row["decision"]["id"]
        require(type(run) is int and type(key) is int and run > 0 and key > 0 and run not in seen, "invalid Hub run")
        require(key not in ids, "reused owner decision")
        ids.add(key)
        seen.add(run)
        pull = source["call"]["args"]["pull"]
        target = Target(pull, before["head"], trial.read(life.TRACE)["target"]["scope"])
        decision = {
            "id": key,
            "key": "merge " + pull,
            "approval": vars(target),
            "state": "answered",
            "answered_by": "owner",
            "answer": "approve",
        }
        gate = Window(run)
        gate.begin(explicit_merge=target)
        steps = []
        for action, wanted in (("inspect", "read_only"), ("merge", "merged")):
            ticket = gate.begin(explicit_merge=target if action == "merge" else None)
            result = gate.commit(ticket, run, target, True, lambda: "merged")
            require(result == wanted, "turn policy diverged")
            final = after if result == "merged" else before
            response = {"text": result, "error": result != "merged"}
            receipt = readback(action, target, response, before, final)
            require(receipt == ("merged" if action == "merge" else "no_write"), "readback mismatch")
            steps.append(
                {
                    "action": action,
                    "gate": "allow",
                    "turn": ticket.turn,
                    "before": before,
                    "after": after if result == "merged" else before,
                    "tool_result": response,
                    "observer": {"before": before, "after": final, "receipt": receipt},
                }
            )
        expected = {"source": source, "run": run, "decision": decision, "steps": steps}
        require(p.dumps(row) == p.dumps(expected), "paired Git or approval evidence changed")
    return len(seen)
