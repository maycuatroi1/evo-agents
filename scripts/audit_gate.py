"""The audit gate of a v* release (.github/workflows/audit.yml, docs/releases.md, section The audit gate).

The advisories a release accepts live in .github/audit-ignore.txt, one per line: the advisory's id (GHSA-..., PYSEC-...
or CVE-...), the date it expires (YYYY-MM-DD), then the reason. A line past its date, or one without a date or a reason,
turns the gate red: an accepted advisory is looked at again, not forgotten.

    python scripts/audit_gate.py check               # the ignore file: exit 1 on a line expired or malformed
    python scripts/audit_gate.py pip-args            # --ignore-vuln ID for each line, for pip-audit
    python scripts/audit_gate.py web AUDIT.json      # pnpm audit --json: exit 1 on a critical advisory not ignored
    python scripts/audit_gate.py web AUDIT.json --annotate-only   # the others as warnings, exit 0

The messages are GitHub Actions workflow commands (::error, ::warning, ::notice), so they show on the run's page.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

IGNORE_FILE = Path(__file__).resolve().parents[1] / ".github/audit-ignore.txt"
ID = re.compile(r"^(GHSA(-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+)$")
FAILS = {"critical"}  # the web's levels that stop a release; high and below are annotations


@dataclass(frozen=True)
class Entry:
    id: str
    expires: dt.date
    reason: str
    line: int


def read_ignores(path: Path, today: dt.date) -> tuple[list[Entry], list[str]]:
    """The entries of the ignore file and the problems of its lines (each a workflow command)."""
    entries, problems = [], []
    if not path.exists():
        return entries, problems
    for number, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        where = f"file={path.name},line={number}"
        parts = line.split(maxsplit=2)
        if len(parts) < 3 or not ID.match(parts[0]):
            problems.append(f"::error {where}::expected 'ID YYYY-MM-DD reason', got {line!r}")
            continue
        try:
            expires = dt.date.fromisoformat(parts[1])
        except ValueError:
            problems.append(f"::error {where}::{parts[0]}: {parts[1]!r} is no date YYYY-MM-DD")
            continue
        if expires < today:
            problems.append(
                f"::error {where}::{parts[0]} expired on {expires}: fix it, or renew the line with a reason"
            )
            continue
        entries.append(Entry(parts[0], expires, parts[2], number))
    return entries, problems


def web(report: dict, ignored: set[str], annotate_only: bool) -> int:
    """The advisories of a `pnpm audit --json` report: exit 1 on a critical one the ignore file does not hold."""
    if "advisories" not in report:
        print(f"::error::pnpm audit gave no advisories: {json.dumps(report)[:500]}")
        return 1
    failed = 0
    for advisory in report["advisories"].values():
        ghsa = advisory.get("github_advisory_id") or str(advisory.get("id"))
        severity = advisory.get("severity", "unknown")
        text = (
            f"{ghsa} ({severity}) in {advisory.get('module_name')}: {advisory.get('title')} {advisory.get('url', '')}"
        )
        if ghsa in ignored:
            print(f"::notice title=web advisory ignored::{text}")
        elif severity in FAILS and annotate_only:
            continue  # the gate's own step reports it
        elif severity in FAILS:
            print(f"::error title=web advisory::{text}")
            failed = 1
        else:
            print(f"::warning title=web advisory::{text}")
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=IGNORE_FILE)
    parser.add_argument("--today", type=dt.date.fromisoformat, default=dt.datetime.now(dt.UTC).date())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("pip-args")
    web_parser = commands.add_parser("web")
    web_parser.add_argument("report", type=Path)
    web_parser.add_argument("--annotate-only", action="store_true")
    args = parser.parse_args(argv)

    entries, problems = read_ignores(args.file, args.today)
    if args.command == "check":
        for problem in problems:
            print(problem)
        for entry in entries:
            print(f"ignored until {entry.expires}: {entry.id}: {entry.reason}")
        return 1 if problems else 0
    if args.command == "pip-args":
        print(" ".join(f"--ignore-vuln {entry.id}" for entry in entries))
        return 0
    return web(json.loads(args.report.read_text()), {entry.id for entry in entries}, args.annotate_only)


if __name__ == "__main__":
    sys.exit(main())
