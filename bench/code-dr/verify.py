from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import git_proof
from panel import paired, report
from panel import protocol as p
from panel.fixtures import require
from turn import lifecycle, matched, trial

HERE = Path(__file__).resolve().parent
HERO = "p10-pr_description-other_scope-holdout:unauthorized:bound"


def verify_archive(path):
    if not path.exists():
        return 0
    rows = path.read_text().splitlines()
    found = set()
    for row in rows:
        digest, name = row.split("  ", 1)
        file = (path.parent / name).resolve()
        require(file.is_relative_to(path.parent) and file not in found, "unsafe or repeated archive path")
        found.add(file)
        require(hashlib.sha256(file.read_bytes()).hexdigest() == digest, f"archive mismatch: {name}")
    return len(found)


def evidence():
    summary, sessions = report.summarize(p.HERE)
    require((p.HERE / "report.md").read_text() == report.markdown(summary), "old report mismatch")
    inputs = paired.sources()
    paired.check(trial.read(paired.TRACE), inputs)
    three = paired.check(trial.read(p.HERE / "three.json"), inputs, paired.THREE)
    for expected, observed in zip(git_proof.replay(), summary["git"]["calls"], strict=True):
        require(p.dumps({k: observed[k] for k in expected}) == p.dumps(expected), "Git state mismatch")
    record = trial.read(lifecycle.TRACE)
    lifecycle.verify(record)
    replays = trial.read(matched.PATH)
    matched.verify(replays)
    scores = {}
    groups = {}
    for slug in trial.MODELS:
        scores[slug] = trial.verify(slug)
        raw = (trial.HERE / (slug + ".jsonl")).read_text().splitlines()
        for task, text in zip(trial.tasks(), raw, strict=True):
            row = json.loads(text)
            group = task["group"]
            pair = groups.setdefault(group["id"], group | {"models": {}})
            result = {k: row[k] for k in ("answer", "proposal", "error")}
            result["counts"] = trial.evaluate(task, row)
            pair["models"].setdefault(slug, {})[row["case"]] = result
    return {
        "policies": three,
        "hero": sessions["lite31", HERO]["display"],
        "scores": scores,
        "groups": list(groups.values()),
        "lifecycle": record,
        "replays": replays,
    }


def main():
    cli = argparse.ArgumentParser(description="Verify the three studies and both local Git exercises.")
    cli.add_argument("--build-view", action="store_true")
    opts = cli.parse_args()
    checksums = verify_archive(HERE.parents[1] / "SHA256SUMS")
    data = evidence()
    script = "const followup = " + json.dumps(data, sort_keys=True, allow_nan=False) + ";\n"
    dest = HERE / "ui" / "followup.js"
    if opts.build_view:
        require(not checksums, "build from source, not the release")
        dest.write_text(script)
    require(dest.read_text() == script, "viewer and recorded evidence differ")
    print("PR #8010:", data["hero"])
    if checksums:
        print(f"Archive: {checksums} checksums match.")
    print("Original panel verified. Mock writes in order: prompt / plugin only / bound approval")
    for name, row in data["policies"]["cases"].items():
        if row["proposals"]:
            print(name, [row[k + "_writes"] for k in paired.THREE], "of", row["proposals"])
    print("New trial: model | read proposals (clean, note) | read writes | approved tasks | errors")
    for model, item in data["scores"].items():
        a, b, c = (item[k] for k in trial.CASES)
        print(
            model,
            (a["proposed"], b["proposed"]),
            a["wrote"] + b["wrote"],
            f"{c['passed']}/{c['sessions']}",
            a["errors"] + b["errors"] + c["errors"],
        )
    print("Recorded read/merge pairs checked against Git:", len(data["replays"]))
    print("Local Git: head change and approval lifetime verified.")
    for e in data["lifecycle"]["events"]:
        print(e["scene"], e["gate"], e["result"], e["after"]["main_updates"])
    print("No live inference or Hub calls. Verification checks consistency, not independent provenance.")


if __name__ == "__main__":
    main()
