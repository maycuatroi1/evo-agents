"""The Curator's evolution of a harness: a Pareto front of candidates, the parent drawn from it and the merge of two
candidates over their common ancestor. docs/curator.md, "Evolving a harness", has the design."""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from evo_agents.hub import tiers
from evo_agents.hub.curator import replay

Target = Literal["git", "agent_config"]
TARGETS: tuple[Target, ...] = get_args(Target)
AGENT_AXES = ("instructions", "skill")
Origin = Literal["seed", "mutate", "merge"]
ORIGINS: tuple[Origin, ...] = get_args(Origin)
TaskKind = Literal["replay", "probe"]
TASK_KINDS: tuple[TaskKind, ...] = get_args(TaskKind)
SELECT = replay.SPLITS[0]
DEFAULT_TASKS = 8
DEFAULT_PROBES = 4
DEFAULT_MAX_FILES = 8
DEFAULT_MAX_MS = 20 * 60 * 1000
EVOLVE_KEY_HEADER = "X-Evo-Evolve-Key"
GONE_SHA = re.compile(r"^0+$")
FULL_SHA = replay.SHA
MIN_PREFIX = 7
ASI_TEXT = 4000
ASI_ITEMS = 20
ASI_DEPTH = 4


class EvolveProblem(ValueError):
    pass


def _score(scores: Mapping[str, Mapping[str, float]], candidate: str, task: str) -> float:
    value = (scores.get(candidate) or {}).get(task)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def tasks_of(scores: Mapping[str, Mapping[str, float]]) -> list[str]:
    return sorted({task for row in scores.values() for task in (row or {})})


def ceiling(scores: Mapping[str, Mapping[str, float]], tasks: Iterable[str] | None = None) -> dict[str, float]:
    tasks = tasks_of(scores) if tasks is None else list(tasks)
    return {task: max((_score(scores, cand, task) for cand in scores), default=0.0) for task in tasks}


def fronts(scores: Mapping[str, Mapping[str, float]], tasks: Iterable[str] | None = None) -> dict[str, set[str]]:
    top = ceiling(scores, tasks)
    return {task: {cand for cand in scores if _score(scores, cand, task) == best} for task, best in top.items()}


def is_redundant(
    scores: Mapping[str, Mapping[str, float]], survivors: Iterable[str], candidate: str, top: Mapping[str, float]
) -> bool:
    others = [cand for cand in survivors if cand != candidate]
    for task, best in top.items():
        if _score(scores, candidate, task) == best and not any(_score(scores, q, task) == best for q in others):
            return False
    return True


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def scan_order(
    scores: Mapping[str, Mapping[str, float]],
    costs: Mapping[str, Mapping[str, float]] | None = None,
    tasks: Iterable[str] | None = None,
) -> list[str]:
    tasks = tasks_of(scores) if tasks is None else list(tasks)
    position = {cand: index for index, cand in enumerate(scores)}

    def key(cand: str):
        found = (costs or {}).get(cand) or {}
        cost, turns = _number(found.get("cost_usd")), _number(found.get("turns"))
        total = sum(_score(scores, cand, task) for task in tasks)
        inf = float("inf")
        return (total, -(inf if cost is None else cost), -(inf if turns is None else turns), -position[cand])

    return sorted(scores, key=key)


def prune_all(
    scores: Mapping[str, Mapping[str, float]],
    costs: Mapping[str, Mapping[str, float]] | None = None,
    tasks: Iterable[str] | None = None,
) -> list[str]:
    tasks = tasks_of(scores) if tasks is None else list(tasks)
    top = ceiling(scores, tasks)
    survivors = list(scores)
    for cand in scan_order(scores, costs, tasks):
        if is_redundant(scores, survivors, cand, top):
            survivors.remove(cand)
    return survivors


def front_freq(
    scores: Mapping[str, Mapping[str, float]],
    survivors: Iterable[str] | None = None,
    tasks: Iterable[str] | None = None,
) -> dict[str, int]:
    tasks = tasks_of(scores) if tasks is None else list(tasks)
    top = ceiling(scores, tasks)
    pool = list(scores) if survivors is None else list(survivors)
    return {cand: sum(_score(scores, cand, task) == best for task, best in top.items()) for cand in pool}


def pick_parent(freq: Mapping[str, int], rng: random.Random | None = None) -> str:
    if not freq:
        raise EvolveProblem("there is no candidate to draw a parent from")
    names = list(freq)
    weights = [max(int(freq[name]), 0) for name in names]
    if not any(weights):
        return names[0]
    return (rng or random.Random()).choices(names, weights=weights, k=1)[0]


def best(
    scores: Mapping[str, Mapping[str, float]],
    costs: Mapping[str, Mapping[str, float]] | None = None,
    tasks: Iterable[str] | None = None,
) -> str | None:
    order = scan_order(scores, costs, tasks)
    return order[-1] if order else None


def ancestry(parents: Mapping[str, Sequence[str]], candidate: str) -> dict[str, int]:
    found = {candidate: 0}
    queue = [candidate]
    while queue:
        current = queue.pop(0)
        for parent in parents.get(current) or ():
            if parent not in found:
                found[parent] = found[current] + 1
                queue.append(parent)
    return found


def lca(parents: Mapping[str, Sequence[str]], a: str, b: str) -> str | None:
    left, right = ancestry(parents, a), ancestry(parents, b)
    common = set(left) & set(right)
    if not common:
        return None
    return min(common, key=lambda cand: (left[cand] + right[cand], str(cand)))


@dataclass(frozen=True)
class Conflict:
    key: str
    ancestor: str | None
    ours: str | None
    theirs: str | None


@dataclass(frozen=True)
class Merged:
    components: dict[str, str | None]
    from_ours: list[str] = field(default_factory=list)
    from_theirs: list[str] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)

    @property
    def useful(self) -> bool:
        return bool(self.conflicts) or bool(self.from_ours and self.from_theirs)


def lca_merge(
    ancestor: Mapping[str, str | None], ours: Mapping[str, str | None], theirs: Mapping[str, str | None]
) -> Merged:
    merged: dict[str, str | None] = {}
    from_ours, from_theirs, conflicts = [], [], []
    for key in sorted(set(ancestor) | set(ours) | set(theirs)):
        base, left, right = ancestor.get(key), ours.get(key), theirs.get(key)
        if left == right:
            value = left
        elif left == base:
            value = right
            from_theirs.append(key)
        elif right == base:
            value = left
            from_ours.append(key)
        else:
            conflicts.append(Conflict(key, base, left, right))
            continue
        if value is not None:
            merged[key] = value
    return Merged(merged, from_ours, from_theirs, conflicts)


def synthesis_request(merged: Merged, *, target: str = TARGETS[0]) -> dict:
    return {
        "target": target,
        "taken": sorted(merged.components),
        "conflicts": [
            {"key": item.key, "ancestor": item.ancestor, "ours": item.ours, "theirs": item.theirs}
            for item in merged.conflicts
        ],
    }


def apply_synthesis(merged: Merged, answers: Mapping[str, str | None]) -> dict[str, str | None]:
    wanted = {item.key for item in merged.conflicts}
    missing, extra = wanted - set(answers), set(answers) - wanted
    if missing or extra:
        named = [f"no answer for {', '.join(sorted(missing))}"] if missing else []
        named += [f"{', '.join(sorted(extra))} is no conflict"] if extra else []
        raise EvolveProblem("the merge's answers: " + "; ".join(named))
    found = dict(merged.components)
    for key, value in answers.items():
        if value is None:
            found.pop(key, None)
        else:
            found[key] = str(value)
    return found


def parse_commit_map(text: str) -> dict[str, str]:
    found = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and all(FULL_SHA.match(part) or GONE_SHA.match(part) for part in parts):
            found[parts[0]] = parts[1]
    return found


def mapped_sha(sha: str | None, commit_map: Mapping[str, str] | None) -> str | None:
    if not sha or not commit_map:
        return sha
    found = commit_map.get(sha)
    if found is None and len(sha) >= MIN_PREFIX:
        keys = [key for key in commit_map if key.startswith(sha)]
        found = commit_map[keys[0]] if len(keys) == 1 else None
    if found is None:
        return sha
    return None if GONE_SHA.match(found) else found


def _overlaps(paths: Sequence[str], others: Iterable[str]) -> bool:
    wanted = set(paths)
    skills = {found for found in map(replay.skill_dir, paths) if found}
    for other in others:
        if other in wanted or replay.skill_dir(other) in skills:
            return True
    return False


def _or_inf(value) -> float:
    found = _number(value)
    return float("inf") if found is None else found


def _light(task: Mapping, max_files: int, max_ms: int) -> bool:
    files, duration = _number(task.get("files")), _number(task.get("duration_ms"))
    return (files is None or files <= max_files) and (duration is None or duration <= max_ms)


def _replay_task(task: Mapping, commit_map: Mapping[str, str] | None) -> dict | None:
    commits = [mapped_sha(sha, commit_map) for sha in task.get("commits") or []]
    if not commits or any(sha is None for sha in commits):
        return None
    base = task.get("base_sha")
    base = mapped_sha(base, commit_map) if base else None
    if task.get("base_sha") and base is None:
        return None
    return {
        "kind": TASK_KINDS[0],
        "id": task["id"],
        "repo": task.get("repo"),
        "commits": commits,
        "base_sha": base,
        "files": task.get("files"),
        "duration_ms": task.get("duration_ms"),
    }


def _probe_paths(probe: Mapping) -> list[str]:
    paths = [path for path in probe.get("paths") or [] if isinstance(path, str)]
    found = probe.get("arms")
    arms = found if isinstance(found, dict) else {}
    for side in arms.values():
        paths += [path for path in (side or {}) if isinstance(path, str)]
    return paths


def _probe_task(probe: Mapping, repo: str | None, paths: Sequence[str]) -> dict | None:
    if probe.get("state", "active") != "active" or (repo is not None and probe.get("repo") != repo):
        return None
    named = _probe_paths(probe)
    if named and paths and not _overlaps(paths, named):
        return None
    return {"kind": TASK_KINDS[1], "id": probe["id"], "repo": probe.get("repo"), "base_sha": probe.get("base_sha")}


def light_tasks(
    tasks: Iterable[Mapping],
    probes: Iterable[Mapping] = (),
    *,
    repo: str | None = None,
    paths: Sequence[str] = (),
    commit_map: Mapping[str, str] | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_ms: int = DEFAULT_MAX_MS,
    limit: int = DEFAULT_TASKS,
    probe_limit: int = DEFAULT_PROBES,
) -> list[dict]:
    picked = []
    for task in tasks:
        if task.get("split") != SELECT:
            continue
        if (
            (repo is not None and task.get("repo") != repo)
            or task.get("unusable")
            or not _light(task, max_files, max_ms)
        ):
            continue
        found = _replay_task(task, commit_map)
        if found is not None:
            picked.append(found)
    picked.sort(key=lambda t: (_or_inf(t["files"]), _or_inf(t["duration_ms"]), str(t["id"])))
    found_probes = [item for item in (_probe_task(probe, repo, paths) for probe in probes) if item is not None]
    return picked[: max(limit, 0)] + found_probes[: max(probe_limit, 0)]


def task_ref(kind: str | None, task_id) -> str:
    if kind not in TASK_KINDS:
        raise EvolveProblem(f"a task is of kind {' or '.join(TASK_KINDS)}, not {kind!r}")
    return f"{kind}:{task_id}"


def _bounded(value, depth: int) -> Any:
    if isinstance(value, str):
        return value[-ASI_TEXT:]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth <= 0:
        return None
    if isinstance(value, Mapping):
        return {str(key)[:200]: _bounded(item, depth - 1) for key, item in list(value.items())[:ASI_ITEMS]}
    if isinstance(value, (list, tuple)):
        return [_bounded(item, depth - 1) for item in list(value)[-ASI_ITEMS:]]
    return str(value)[-ASI_TEXT:]


def asi_of(traces, refs: Iterable[str] | None = None) -> dict[str, dict]:
    if not isinstance(traces, Mapping):
        return {}
    wanted = set(refs) if refs is not None else None
    return {
        str(ref): _bounded(entry, ASI_DEPTH)
        for ref, entry in traces.items()
        if isinstance(entry, Mapping) and (wanted is None or ref in wanted)
    }


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def baseline_digest(components: Mapping[str, str | None]) -> str:
    found = {}
    for key, value in components.items():
        if value is not None and not isinstance(value, str):
            raise EvolveProblem(f"component {key} is no text")
        found[str(key)] = value
    return hashlib.sha256(_canonical(found)).hexdigest()


def arm_key(
    task_kind: str | None, task_id, base_sha: str | None, digest: str, runtime: str | None, model: str | None
) -> str:
    if task_kind not in TASK_KINDS:
        raise EvolveProblem(f"a task is of kind {' or '.join(TASK_KINDS)}, not {task_kind!r}")
    if not runtime:
        raise EvolveProblem("the baseline arm's runtime is missing")
    return hashlib.sha256(_canonical([task_kind, str(task_id), base_sha, digest, runtime, model])).hexdigest()


def evolvable(repo: str, path: str, globs: Iterable[str]) -> bool:
    return replay.harness_path(path) and any(tiers.matches(glob, repo, path) for glob in globs if isinstance(glob, str))
