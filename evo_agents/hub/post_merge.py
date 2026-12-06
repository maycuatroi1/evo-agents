"""What follows a merge of the hub's merge queue on GitLab: the checks after it, the PROD release, a failing
check's culprit, its revert and rollback, and the audit samples. Pure functions (docs/merge-queue.md)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from evo_agents.hub import diff_signs

RESULTS = ("passed", "failed", "none")
SAMPLE_RESULTS = ("ok", "faulty")
UAT_STATES = ("merged", "verifying")
CULPRIT_STATES = ("reverting", "reverted")
FLIGHT_STATES = ("releasing", "rolling_back")
REVERT = "revert"
REVERT_BRANCH = "evo-revert/{iid}"
ROLLBACK_VARIABLE = "EVO_ROLLBACK_TO_SHA"
GREEN = "success"
MANUAL = "manual"
PIPELINE_GREEN = frozenset({GREEN, MANUAL})
WAITING = frozenset({"created", "waiting_for_resource", "preparing", "pending", "running", "scheduled"})
RETRYABLE = frozenset({"failed", "canceled"})
MAX_SUSPECTS = 50
DAY_SECONDS = 86400


def job_step(status: str | None, *, played: bool, retried: bool) -> str:
    if status is None:
        return "none"
    if status == MANUAL:
        return "wait" if played else "play"
    if status == GREEN:
        return "passed"
    if status in WAITING:
        return "wait"
    if status in RETRYABLE and not retried:
        return "retry"
    return "failed" if status == "failed" else "none"


def pipeline_step(status: str | None, *, retried: bool) -> str:
    if status is None or status in WAITING:
        return "wait"
    if status in PIPELINE_GREEN:
        return "passed"
    if status in RETRYABLE and not retried:
        return "retry"
    return "failed" if status == "failed" else "none"


def latest_jobs(jobs: Iterable) -> dict:
    found: dict = {}
    for job in jobs:
        if job.name not in found or job.id > found[job.name].id:
            found[job.name] = job
    return found


@dataclass(frozen=True)
class Settled:
    passed: tuple[int, ...] = ()
    cleared: tuple[tuple[int, int], ...] = ()
    culprit: int | None = None
    suspects: tuple[int, ...] = ()


def settle(results: Iterable[tuple[int, str | None]], *, revert_pending: bool = False) -> Settled:
    rows = list(results)
    last = max((i for i, (_, result) in enumerate(rows) if result == "passed"), default=None)
    passed, cleared = [], []
    if last is not None:
        good = rows[last][0]
        for row_id, result in rows[:last]:
            if result == "passed":
                passed.append(row_id)
            else:
                cleared.append((row_id, good))
        passed.append(good)
    rest = rows[last + 1 :] if last is not None else rows
    failing = [i for i, (_, result) in enumerate(rest) if result in ("failed", "none")]
    if not failing or revert_pending or rest[0][1] is None:
        return Settled(tuple(passed), tuple(cleared))
    if rest[0][1] == "failed":
        return Settled(tuple(passed), tuple(cleared), culprit=rest[0][0])
    return Settled(tuple(passed), tuple(cleared), suspects=tuple(row_id for row_id, _ in rest[: failing[-1] + 1]))


def prod_culprit(target: int, carried: Iterable[int], result: str) -> int | None:
    return target if result == "failed" and not list(carried) else None


@dataclass(frozen=True)
class Candidate:
    id: int
    passed: bool
    behind: bool
    eligible: bool


def deploy_target(candidates: Iterable[Candidate], release: str) -> tuple[int, list[int]] | None:
    rows = list(candidates)
    able = [i for i, row in enumerate(rows) if row.passed and not row.behind]
    if release != "immediate":
        able = [i for i in able if rows[i].eligible]
    if not able:
        return None
    index = able[0] if release == "immediate" else able[-1]
    return rows[index].id, [row.id for row in rows[:index]]


def newest_first(commits: Iterable, head: str | None) -> list[str]:
    listed = [commit for commit in commits if getattr(commit, "id", None)]
    by_id = {commit.id: commit for commit in listed}
    order, at = [], head
    while at in by_id and at not in order:
        order.append(at)
        parents = by_id[at].parent_ids
        at = parents[0] if parents else None
    return order + [commit.id for commit in listed if commit.id not in order]


def _sides(diff: diff_signs.FileDiff) -> tuple[str | None, str | None]:
    if diff.status == "added":
        return None, diff.path
    if diff.status == "removed":
        return diff.old_path or diff.path, None
    return diff.old_path or diff.path, diff.path


def _patch(files: Iterable[diff_signs.FileDiff], *, undone: bool) -> list:
    key = []
    for diff in files:
        before, after = _sides(diff)
        added, removed = [text for _, text in diff.added], [text for _, text in diff.removed]
        key.append([after, before, removed, added] if undone else [before, after, added, removed])
    return sorted(key, key=repr)


def undo_problem(revert: list[diff_signs.FileDiff], merged: list[diff_signs.FileDiff]) -> str | None:
    if not merged:
        return "GitLab lists no diff of the merge request it reverts"
    if not all(diff.readable for diff in [*revert, *merged]):
        return "its diff, or the one it reverts, holds a file the hub cannot read: a person checks it"
    if _patch(revert, undone=False) != _patch(merged, undone=True):
        return "its diff is not the exact inverse of the diff merged: a person checks it"
    return None


def sampled(rate: float, draw: float) -> bool:
    return draw < rate


def agent_of(source: str, profile: str | None) -> str | None:
    return "person" if source == "label" else profile


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def figures(rows: Iterable[Mapping], *, rolled_back: set[int], faulty: set[int]) -> list[dict]:
    groups: dict[tuple, dict] = {}
    for row in rows:
        key = (row["repo"], agent_of(row["source"], row["profile"]), row["model"])
        group = groups.setdefault(key, {"rows": [], "waited": [], "to_uat": [], "to_prod": []})
        group["rows"].append(row)
        for name in ("waited", "to_uat", "to_prod"):
            if row[name] is not None:
                group[name].append(row[name])
    found = []
    for (repo, agent, model), group in sorted(groups.items(), key=lambda item: tuple(map(str, item[0]))):
        kept = group["rows"]
        culprits = {row["id"] for row in kept if row["state"] in CULPRIT_STATES}
        rolled = {row["id"] for row in kept if row["id"] in rolled_back}
        wrong = {row["id"] for row in kept if row["judged"]} & (culprits | rolled | faulty)
        found.append(
            {
                "repo": repo,
                "agent": agent,
                "model": model,
                "merged": len(kept),
                "reverted": len(culprits),
                "rolled_back": len(rolled),
                "judge_misses": len(wrong),
                "wait_seconds": _mean(group["waited"]),
                "wait_seconds_max": max(group["waited"], default=None),
                "uat_seconds": _mean(group["to_uat"]),
                "prod_seconds": _mean(group["to_prod"]),
            }
        )
    return found


def revert_title(iid: int, title: str | None) -> str:
    return f"Revert !{iid}: {' '.join(str(title or '').split())}"[:255]


def revert_description(project: str, iid: int, target: str, why: str, shas: list[str]) -> str:
    commits = "\n".join(f"- {sha}" for sha in shas)
    return (
        f"Opened by the evo-agents hub's merge queue of project {project}: it reverts !{iid} on {target}, the newest "
        f"commit first, because {why}.\n\n{commits}\n\nThe queue merges it first, once its pipeline is green and its "
        "diff undoes the merged one exactly."
    )


def iids(values: Iterable[int | None]) -> str:
    return ", ".join(f"!{value}" for value in values if value is not None)
