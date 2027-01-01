"""pytest plugin of drift_check: records which skips came from a missing Postgres, one JSON line per skip."""

from __future__ import annotations

import json
import os

REPORT_ENV = "EVO_DRIFT_SKIPS_FILE"
DB = "db"
OTHER = "other"
UNCLEAR = "unclear"


def missing_database_reason() -> str | None:
    try:
        from tests.hub import pg
    except Exception:  # noqa: BLE001 - without the reason text nothing can be classified
        return None
    return pg.SKIP_REASON


def classify(report) -> str:
    if getattr(report, "wasxfail", None) is not None:
        return ""
    longrepr = report.longrepr
    if not isinstance(longrepr, tuple) or len(longrepr) != 3 or not isinstance(longrepr[2], str):
        return UNCLEAR
    expected = missing_database_reason()
    if expected is None:
        return UNCLEAR
    return DB if longrepr[2].removeprefix("Skipped: ") == expected else OTHER


def record(kind: str, report) -> None:
    path = os.environ.get(REPORT_ENV)
    if not path or not report.skipped:
        return
    verdict = classify(report)
    if not verdict:
        return
    line = json.dumps({"kind": kind, "id": report.nodeid, "class": verdict}) + "\n"
    with open(path, "a", encoding="utf-8") as out:
        out.write(line)


def pytest_collectreport(report) -> None:
    record("module", report)


def pytest_runtest_logreport(report) -> None:
    record("case", report)


def merge_reasons(lines: list[str], strict: bool) -> dict[tuple[str, str], str] | None:
    seen: dict[tuple[str, str], str] = {}
    for text in lines:
        try:
            entry = json.loads(text)
            key, verdict = (entry["kind"], entry["id"]), entry["class"]
        except (ValueError, KeyError):
            if strict:
                return None
            continue
        seen[key] = verdict if seen.get(key, verdict) == verdict else UNCLEAR
    return seen


def tally(seen: dict[tuple[str, str], str], counts: dict[str, int], changed: set[str] | None = None) -> dict[str, int]:
    for (kind, nodeid), verdict in seen.items():
        if changed is not None and (not isinstance(nodeid, str) or nodeid.split("::", 1)[0] not in changed):
            continue
        if verdict == UNCLEAR:
            counts["unclear"] += 1
        elif kind == "module":
            counts["modules"] += 1
            counts["modules_db"] += verdict == DB
        elif verdict == DB:
            counts["cases_db"] += 1
    return counts


def summarize(path: str) -> dict[str, int]:
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        lines = []
    seen = merge_reasons(lines, strict=False)
    return tally(seen, {"modules": 0, "modules_db": 0, "cases_db": 0, "unclear": 0})


def describe(counts: dict[str, int]) -> str:
    return (
        f"drift_check: skipped {counts['modules']} modules at collection ({counts['modules_db']} for missing Postgres),"
        f" {counts['cases_db']} cases for missing Postgres, {counts['unclear']} unclear"
    )


def summarize_changed(path: str, changed: set[str] | None) -> dict[str, int] | None:
    if changed is None:
        return None
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return None
    seen = merge_reasons(lines, strict=True)
    if seen is None:
        return None
    counts = {"files": len(changed), "modules": 0, "modules_db": 0, "cases_db": 0, "unclear": 0}
    return tally(seen, counts, changed)


def describe_changed(counts: dict[str, int] | None) -> str:
    if counts is None:
        return "drift_check: skips in the changed test files: data is missing (change list or report not usable)"
    return (
        f"drift_check: skips in the {counts['files']} changed test files: {counts['modules']} modules skipped at collection"
        f" ({counts['modules_db']} for missing Postgres); {counts['cases_db']} cases skipped for missing Postgres;"
        f" {counts['unclear']} unclear"
    )
