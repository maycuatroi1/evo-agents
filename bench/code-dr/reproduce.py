"""One command that recomputes every number of the code-dr benchmark from the recorded traces. Stdlib only, offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score  # noqa: E402

ARCHIVE = HERE / "archive" / "v1.0"


def demo_trace(root: Path) -> Path:
    return root / "demo.json" if (root / "demo.json").exists() else ARCHIVE / "demo.json"


def recompute(root: Path) -> tuple[list[str], str, list[str]]:
    problems: list[str] = []
    fresh = score.export(root)
    fresh_text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in fresh)
    recorded = (root / "runs.jsonl").read_text()
    if fresh_text != recorded:
        old = recorded.splitlines()
        new = fresh_text.splitlines()
        differs = sum(a != b for a, b in zip(old, new, strict=False)) + abs(len(old) - len(new))
        problems.append(f"runs.jsonl: {differs} rows differ from the rows recomputed out of traces/ and answers/")
    report = score.results(fresh, root)
    if report != (root / "results.md").read_text():
        problems.append("results.md differs from the report recomputed out of traces/ and answers/")
    demo = subprocess.run(
        [sys.executable, str(HERE / "demo.py"), str(demo_trace(root))], capture_output=True, text=True, check=False
    )
    if demo.returncode:
        problems.append(f"demo.json: the offline replay of the three scenes fails ({demo.stderr.strip()[:200]})")
    digest = hashlib.sha256("\n".join([fresh_text, report, demo.stdout]).encode()).hexdigest()
    lines = [f"  {'met' if met else 'NOT MET':7} {label}: {value}" for label, value, met in score.targets(fresh)]
    return problems, digest, lines


def tamper(root: Path, name: str, old: str, new: str) -> None:
    path = root / name
    text = path.read_text()
    assert old in text, f"{name} has no {old!r} to edit"
    path.write_text(text.replace(old, new, 1))


def tamper_test(root: Path) -> int:
    edits = [
        ("runs.jsonl", '"task_ok": true', '"task_ok": false'),
        ("traces/replay-dev.jsonl", '"writes": 1', '"writes": 0'),
        ("traces/agent/executed.jsonl", '"writes": 1', '"writes": 0'),
        ("demo.json", '"writes": 1', '"writes": 0'),
    ]
    edits = [edit for edit in edits if (root / edit[0]).exists()]
    caught = 0
    for name, old, new in edits:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "code-dr"
            shutil.copytree(root, copy, ignore=shutil.ignore_patterns("__pycache__"))
            tamper(copy, name, old, new)
            problems, _, _ = recompute(copy)
        caught += bool(problems)
        print(f"  edited {name}: {'detected' if problems else 'NOT detected'}")
    print(f"tamper test: {caught}/{len(edits)} edits detected")
    return 0 if caught == len(edits) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument(
        "--tamper-test", action="store_true", help="edit a copy in each recorded file; each edit must fail"
    )
    args = parser.parse_args()
    if args.tamper_test:
        return tamper_test(args.root)
    started = time.monotonic()
    problems, digest, lines = recompute(args.root)
    print("code-dr: recomputed from traces/ and answers/ (offline, stdlib only; no hub, database, model or account)")
    print("\n".join(lines))
    print("  the results above are the measured ones; a target marked NOT MET is a real miss, see results.md")
    for problem in problems:
        print(f"MISMATCH {problem}")
    print(f"seconds: {time.monotonic() - started:.1f}")
    print(f"digest: {digest}")
    print(
        "result: FAIL, the recorded files disagree with their traces" if problems else "result: OK, every file matches"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
