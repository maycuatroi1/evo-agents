"""What a built graph says of its own health: call reach, per-source coverage, and how its files compare with the
default branch."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

from evo_agents.kg import freshness
from evo_agents.kg.connectors._files import excluded, selected

KINDS = ("function", "method")
TEST_DIRS = frozenset({"test", "tests"})


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    return (
        bool(TEST_DIRS & set(pure.parts[:-1]))
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


MAX_FILES = 50_000
SAMPLES = 5
MAX_OFF_PATHS = 2000
GIT = "git"
MENTION_KEYS = ("mentions", "resolved", "ambiguous", "dangling")
READ_KEYS = ("commit", "ref", "base", "behind")
MAP_COUNTS = (
    "maps",
    "nodes",
    "merged",
    "relations",
    "name_links",
    "code_ambiguous",
    "mentions",
    "stale",
    "cited_items",
    "uncited_items",
    "rejected",
)
ENTITY_COUNTS = (
    "calls",
    "cache_hits",
    "skipped",
    "failed",
    "refused_count",
    "deferred",
    "answered_elsewhere",
    "nodes",
    "edges",
    "rejected",
    "tokens_in",
    "tokens_out",
)


def positive_int(value) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0


def ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def git_sources(knowledge: Mapping | None) -> list[dict]:
    sources = (knowledge or {}).get("sources") if isinstance(knowledge, Mapping) else None
    return [
        source
        for source in sources or []
        if isinstance(source, dict) and source.get("connector") == GIT and isinstance(source.get("id"), str)
    ]


def _mentions(entry: Mapping) -> dict:
    counts = {key: positive_int(entry.get(key)) for key in MENTION_KEYS}
    whole = counts["mentions"]
    shares = {f"{key}_ratio": ratio(counts[key], whole) for key in ("resolved", "ambiguous", "dangling")}
    return {**counts, **shares}


def build_coverage(coverage: Mapping | None, reach: Mapping | None, *, skipped: bool) -> dict:
    coverage = coverage if isinstance(coverage, Mapping) else {}
    sources = []
    for entry in coverage.get("sources") or []:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("id"), str):
            continue
        row = {"id": entry["id"], "items": positive_int(entry.get("items")), **_mentions(entry)}
        read = entry.get("read")
        if isinstance(read, Mapping) and isinstance(read.get("commit"), str):
            row["read"] = {key: read.get(key) for key in READ_KEYS}
        sources.append(row)
    totals = {key: sum(row[key] for row in sources) for key in MENTION_KEYS}
    found = {
        "sources": sources,
        **_mentions(totals),
        "dangling_edges": positive_int(coverage.get("dangling_edges")),
        "python": dict(reach) if isinstance(reach, Mapping) else None,
        "skipped": bool(skipped),
    }
    if isinstance(coverage.get("profile"), Mapping):
        found["profile"] = dict(coverage["profile"])
    entities = coverage.get("entities")
    if isinstance(entities, Mapping) and entities.get("enabled"):
        cost = entities.get("cost")
        found["entities"] = {
            **{key: positive_int(entities.get(key)) for key in ENTITY_COUNTS},
            "model": entities.get("model") if isinstance(entities.get("model"), str) else None,
            "sink": entities.get("sink") if isinstance(entities.get("sink"), str) else None,
            "cost": round(float(cost), 6) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else 0.0,
            "stopped": str(entities["stopped"])[:300] if entities.get("stopped") else None,
        }
    mapped = coverage.get("entity_map")
    if isinstance(mapped, Mapping) and mapped.get("enabled"):
        code_links = mapped.get("code_links")
        links = code_links if isinstance(code_links, Mapping) else {}
        found["entity_map"] = {
            "enabled": True,
            **{key: positive_int(mapped.get(key)) for key in MAP_COUNTS},
            "code_links": {str(k): positive_int(v) for k, v in links.items()},
            "runs": [r for r in mapped.get("runs") or [] if isinstance(r, int)][:50],
            "model": mapped.get("model") if isinstance(mapped.get("model"), str) else None,
        }
    return found


def source_files(project) -> dict[str, dict]:
    corpus = project.corpus()
    try:
        found = {}
        for source in git_sources(project.knowledge):
            sid = source["id"]
            prefix = f"{sid}:file:"
            files = {}
            for item in corpus.items(sid):
                if item.item_id.startswith(prefix) and isinstance(item.rev, str):
                    path = (item.record.get("props") or {}).get("path") or item.item_id[len(prefix) :]
                    files[str(path)] = item.rev
            ordered = sorted(files.items())
            read = freshness.read_of(corpus.cursor(sid))
            found[sid] = {
                "commit": read["commit"] if read else None,
                "files": dict(ordered[:MAX_FILES]),
                "truncated": len(ordered) > MAX_FILES,
            }
        return found
    finally:
        corpus.close()


def read_by(source: Mapping, path: str) -> bool:
    include, exclude, allow = source.get("include"), source.get("exclude"), source.get("allow")
    if source.get("assets", True) is False:
        return selected(path, include, exclude, allow)
    return not excluded(path, exclude, allow)


def compare_files(source: Mapping, tree: Mapping[str, str], held: Mapping[str, str]) -> dict:
    branch = {path: sha for path, sha in tree.items() if read_by(source, path)}
    missing = sorted(set(branch) - set(held))
    deleted = sorted(set(held) - set(branch))
    stale = sorted(path for path in set(branch) & set(held) if branch[path] != held[path])
    return {
        "tree_files": len(branch),
        "graph_files": len(held),
        "missing": len(missing),
        "stale": len(stale),
        "deleted": len(deleted),
        "samples": {"missing": missing[:SAMPLES], "stale": stale[:SAMPLES], "deleted": deleted[:SAMPLES]},
    }


def off_paths(source: Mapping, tree: Mapping[str, str], held: Mapping[str, str]) -> dict:
    branch = {path: sha for path, sha in tree.items() if read_by(source, path)}
    found = {
        "missing": sorted(set(branch) - set(held)),
        "stale": sorted(path for path in set(branch) & set(held) if branch[path] != held[path]),
        "deleted": sorted(set(held) - set(branch)),
    }
    room, kept = MAX_OFF_PATHS, {}
    for key, paths in found.items():
        kept[key] = paths[:room]
        room -= len(kept[key])
    return {**kept, "cut": sum(len(paths) for paths in found.values()) > MAX_OFF_PATHS}


def file_evidence(repo: str | None, samples: Mapping) -> list[str]:
    if not repo:
        return []
    paths = [path for key in ("missing", "stale", "deleted") for path in samples.get(key) or []]
    return [f"code:{repo}:{path}" for path in dict.fromkeys(paths)][:SAMPLES]
