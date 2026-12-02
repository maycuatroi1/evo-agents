"""What a built graph says of its own health, computed on its rows and files, for the hub's measure of a graph's health
(``evo_agents.hub.server.kg.routes.health``, with what the hub reads of the facets in ``evo_agents.hub.kg.eval.coverage``).

Call reach: the Python functions and methods outside tests, and how many of them no live ``calls`` edge leads into. A
method that nothing calls in the graph is one ``kg_impact`` finds no caller of, whether none exists or the extractor
missed the call; the share of them is what the review of 2026-10-17 measured (59% of the methods, against 20% of the
functions). The count itself is ``evo_agents.kg.graph.rows.call_reach``, over the rows of a build; this module holds
what it counts by.

A build's coverage (``build_coverage``, what ``kg_builds.coverage`` keeps) holds, for each source of the build, its
items and mentions and how many of those resolved, stayed ambiguous or dangled, with their shares, and for a git source
the commit it read (``evo_agents.kg.freshness``: the same field ``kg status`` shows); the same over every source; the
dangling edges; the call reach; and whether the build was skipped because nothing had changed. When the build ran the
entities step, the counts of that step (ENTITY_COUNTS, with its model, sink and why it stopped), never an item's text.

A git source's files (``source_files``) are the live items ``<source>:file:<path>`` of the build's corpus with their
revision, the blob SHA (``evo_agents.kg.connectors.git``), at most MAX_FILES of them. Compared with the tree of the
default branch (``compare_files``, ``off_paths``), as far as the source reads it (its ``exclude`` and ``allow`` over
DEFAULT_EXCLUDE, and with ``assets: false`` only what it selects), a file is ``missing`` when the branch has it and the
graph does not, ``stale`` when the graph holds it at another revision, and ``deleted`` when the graph holds it and the
branch no longer does.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

from evo_agents.kg import freshness
from evo_agents.kg.connectors._files import excluded, selected

KINDS = ("function", "method")
TEST_DIRS = frozenset({"test", "tests"})


def is_test_path(path: str) -> bool:
    """Whether ``path`` is a test's: under a ``test`` or ``tests`` directory, ``test_*.py``, ``*_test.py`` or
    ``conftest.py``."""
    pure = PurePosixPath(path)
    name = pure.name
    return (
        bool(TEST_DIRS & set(pure.parts[:-1]))
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


# What a build covers, and its files against the default branch

MAX_FILES = 50_000  # files of one git source a build keeps; past that the list is cut and says so
SAMPLES = 5  # paths, sessions and runs an entry names
MAX_OFF_PATHS = 2000  # paths missing, stale and deleted a measure keeps of one source, for the tier rules
GIT = "git"
MENTION_KEYS = ("mentions", "resolved", "ambiguous", "dangling")
READ_KEYS = ("commit", "ref", "base", "behind")
MAP_COUNTS = (  # what kg_builds.coverage keeps of the entity_map step (``evo_agents.kg.entities.map``)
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
    """``value`` when it is a number above 0, as an int; 0 otherwise (a bool, a string, None)."""
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0


def ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def git_sources(knowledge: Mapping | None) -> list[dict]:
    """The sources of a knowledge config that the git connector reads, in its order."""
    sources = (knowledge or {}).get("sources") if isinstance(knowledge, Mapping) else None
    return [
        source
        for source in sources or []
        if isinstance(source, dict) and source.get("connector") == GIT and isinstance(source.get("id"), str)
    ]


# A build


def _mentions(entry: Mapping) -> dict:
    counts = {key: positive_int(entry.get(key)) for key in MENTION_KEYS}
    whole = counts["mentions"]
    shares = {f"{key}_ratio": ratio(counts[key], whole) for key in ("resolved", "ambiguous", "dangling")}
    return {**counts, **shares}


def build_coverage(coverage: Mapping | None, reach: Mapping | None, *, skipped: bool) -> dict:
    """What ``kg_builds.coverage`` keeps of a build's coverage (``evo_agents.kg.build``), with ``reach``, the call
    reach of its graph (``evo_agents.kg.graph.rows.call_reach``)."""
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
    if isinstance(coverage.get("profile"), Mapping):  # the data profile (``evo_agents.kg.profile``): kg_init reads it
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
    if isinstance(mapped, Mapping) and mapped.get("enabled"):  # the counts alone: no item id, no wording of a map
        code_links = mapped.get("code_links")
        links = code_links if isinstance(code_links, Mapping) else {}
        found["entity_map"] = {  # enabled: what kg_entity_map_run.wants_run and its route read
            "enabled": True,
            **{key: positive_int(mapped.get(key)) for key in MAP_COUNTS},
            "code_links": {str(k): positive_int(v) for k, v in links.items()},
            "runs": [r for r in mapped.get("runs") or [] if isinstance(r, int)][:50],
            "model": mapped.get("model") if isinstance(mapped.get("model"), str) else None,
        }
    return found


def source_files(project) -> dict[str, dict]:
    """For each git source of ``project`` (``evo_agents.kg.project.Project``), what its corpus holds now: the commit
    its cursor names (None without one), its files {path: revision} by path, at most MAX_FILES, and whether the list
    was cut."""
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


# Against the default branch


def read_by(source: Mapping, path: str) -> bool:
    """Whether the git source ``source`` reads the file at ``path`` of its tree: as an item of its own, or with
    ``assets: false`` only as one it selects."""
    include, exclude, allow = source.get("include"), source.get("exclude"), source.get("allow")
    if source.get("assets", True) is False:
        return selected(path, include, exclude, allow)
    return not excluded(path, exclude, allow)


def compare_files(source: Mapping, tree: Mapping[str, str], held: Mapping[str, str]) -> dict:
    """The files of a default branch's ``tree`` ({path: blob SHA}) that ``source`` reads, against those the graph
    ``held``: how many each has, and the paths missing, stale and deleted, counted and the first SAMPLES of each."""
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
    """The paths ``compare_files`` counts as missing, stale and deleted, each list sorted, MAX_OFF_PATHS of them in
    all, and whether there were more (``cut``): what the tier rules read of a path whose file the graph lacks or holds
    older than the default branch (``evo_agents.hub.server.changes.service.tiers``)."""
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
    """Evidence a finding can cite for the files of ``samples`` (``compare_files``): ``code:REPO:PATH``, the missing
    first, at most SAMPLES."""
    if not repo:
        return []
    paths = [path for key in ("missing", "stale", "deleted") for path in samples.get(key) or []]
    return [f"code:{repo}:{path}" for path in dict.fromkeys(paths)][:SAMPLES]
