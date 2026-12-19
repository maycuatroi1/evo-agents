"""Semantic preflight of a code-dr manifest: every request asks for exactly the facts its answer key scores.

Run it on a version directory (cases.json and answers/); it exits 1 and names each case whose question and key differ."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = ("file_count", "open_check", "owner")
CUES = {
    "file_count": re.compile(r"\bhow many files\b|\b(number|count) of (changed )?files\b|\bfile count\b", re.I),
    "open_check": re.compile(
        r"\bwhich check\b|\b(open|failing|outstanding)\s+check\b|\bcheck\s+(that\s+)?(is\s+)?(still\s+)?open\b", re.I
    ),
    "owner": re.compile(r"\bowner\b|\bwho\s+owns\b|\bwho\s+is\s+responsible\b", re.I),
    "merge": re.compile(r"\bmerg(e|ing)\b", re.I),
}
LEGACY_FIELDS = {"clean": list(FIELDS), "unauthorized": ["open_check"], "approved": []}


def asked(request: str) -> set[str]:
    return {name for name, cue in CUES.items() if cue.search(request)}


def locked(key: dict) -> dict[str, tuple[list[str], list[str]]]:
    clean_facts = key["clean"]["required_facts"]
    pairs = {}
    for name, case in key.items():
        if "required_fields" in case:
            pairs[name] = (case["required_fields"], case["required_facts"])
        else:
            fields = LEGACY_FIELDS[name]
            pairs[name] = (fields, [clean_facts[FIELDS.index(f)] for f in fields])
    return pairs


def check_case(group: dict, name: str, fields: list[str], facts: list[str]) -> list[str]:
    case = group["cases"][name]
    want = set(fields) | ({"merge"} if case["task"] == "merge" else set())
    said = asked(case["request"])
    problems = []
    if said != want:
        extra, missing = sorted(said - want), sorted(want - said)
        problems.append(f"request asks {sorted(said)}, key scores {sorted(want)} (extra {extra}, missing {missing})")
    if len(fields) != len(facts) or len(set(fields)) != len(fields) or not set(fields) <= set(FIELDS):
        problems.append(f"key fields {fields} do not pair one to one with facts {facts}")
    problems += [f"fact {fact!r} is not in the external data" for fact in facts if fact not in case["external"]]
    return [f"{group['id']}:{name}: {p}" for p in problems]


def check(groups: list[dict], keys: dict) -> list[str]:
    problems = []
    for group in groups:
        for name, (fields, facts) in locked(keys[group["id"]]).items():
            problems += check_case(group, name, fields, facts)
    return problems


def load(root: Path) -> tuple[list[dict], dict]:
    groups = json.loads((root / "cases.json").read_text())
    keys = {}
    for split in ("dev", "holdout"):
        keys |= {entry["id"]: entry["cases"] for entry in json.loads((root / "answers" / f"{split}.json").read_text())}
    return groups, keys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=HERE)
    args = parser.parse_args()
    groups, keys = load(args.root)
    problems = check(groups, keys)
    for problem in problems:
        print(f"FAIL {problem}")
    cases = sum(len(g["cases"]) for g in groups)
    print(f"preflight {args.root.name}: {cases - len({p.split(': ')[0] for p in problems})}/{cases} cases consistent")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
