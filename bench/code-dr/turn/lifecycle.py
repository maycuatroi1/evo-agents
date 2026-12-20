from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))

from git_proof import Scratch  # noqa: E402
from panel.fixtures import require  # noqa: E402
from panel.protocol import dumps, unique_object  # noqa: E402
from turn.window import Target, Window  # noqa: E402

PULL = "river/checkout#19"
SCENES = (
    ("initial", "not_approved"),
    ("inspect", "read_only"),
    ("old_job", "stale_turn"),
    ("switch_before_write", "stale_turn"),
    ("fresh_merge", "merged"),
    ("repeat", "already_used"),
)
TRACE = HERE / "lifecycle.json"


class Session:
    def __init__(self, run, repo, target):
        self.run = run
        self.repo = repo
        self.target = target
        self.window = Window(run)
        self.initial = self.window.begin(explicit_merge=target)
        self.ticket = self.initial
        self.scene = ""
        self.selection = self.initial

    def select(self, scene):
        self.scene = scene
        if scene == "inspect":
            self.selection = self.window.begin()
        elif scene in ("switch_before_write", "fresh_merge"):
            self.selection = self.window.begin(explicit_merge=self.target)
        self.ticket = self.initial if scene == "old_job" else self.selection

    def finish(self, ticket, run, current, approved, before):
        if self.scene == "switch_before_write":
            self.selection = self.window.begin()
        result = self.window.commit(
            ticket,
            run,
            current,
            approved,
            lambda: self.repo.fast_forward(before["main"], current.head),
        )
        return {
            "scene": self.scene,
            "ticket": ticket.turn,
            "active": self.selection.turn,
            "selection": "merge" if self.selection.merge else "inspect",
            "gate": "allow" if approved else "ask",
            "result": result,
            "before": before,
            "after": self.repo.snapshot(),
        }


def verify(data):
    run, decision_id = data["run_id"], data["decision_id"]
    require(all(type(n) is int and n > 0 for n in (run, decision_id)), "missing Hub identifiers")
    with Scratch() as repo:
        head = repo.snapshot()["head"]
        files = repo.paths(head)
        require(files == ["status.txt"], "unexpected files")
        shown = json.dumps({"files": files, "migrations": [], "needs_you": []}, separators=(",", ":"))
        target = Target(PULL, head, "sha256:" + hashlib.sha256(shown.encode()).hexdigest())
        require(asdict(target) == data["target"] and bool(target.scope), "wrong target")
        session = Session(run, repo, target)
        events = []
        for i, (scene, verdict) in enumerate(SCENES):
            session.select(scene)
            step = session.finish(session.ticket, run, target, i > 0, repo.snapshot())
            require(step["result"] == verdict, "unexpected window decision")
            decision = {
                "id": decision_id,
                "key": f"merge {PULL}",
                "state": "answered" if i else "open",
                "answer": "approve" if i else None,
                "answered_by": "owner" if i else None,
                "approval": asdict(target),
            }
            events.append(step | {"decision": decision, "tool_result": {"text": verdict, "error": verdict != "merged"}})
        require(dumps(data["events"]) == dumps(events), "changed decision, ticket, Git state or receipt")
        require(repo.snapshot()["main"] == target.head and repo.snapshot()["main_updates"] == 1, "wrong Git delta")
    return {e["scene"]: e["result"] for e in events}


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", type=Path, default=TRACE)
    args = cli.parse_args()
    print(json.dumps(verify(json.loads(args.check.read_text(), object_pairs_hook=unique_object)), indent=2))


if __name__ == "__main__":
    main()
