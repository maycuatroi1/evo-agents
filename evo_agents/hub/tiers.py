"""The tier rules of the Curator: how far a change the Reviewer proposes may go without its owner
(``docs/curator.md``)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

REJECTED_DAYS = 30
EVIDENCE_FACTOR = 2

ChangeKind = Literal[
    "docs",
    "memory",
    "test_add",
    "kg_source",
    "fix",
    "refactor",
    "lint",
    "skill",
    "cli",
    "release_prep",
    "revert",
    "agent_config",
    "feature",
    "api_change",
    "schema_change",
    "global_config",
    "dependency_major",
    "operation",
    "test_loosen",
    "verify_change",
    "ci_change",
    "credentials",
    "curator_rules",
]
CHANGE_KINDS: dict[str, tuple[int, str]] = {
    "docs": (0, "documentation or figures that drifted from the code, such as a version or a path in CLUSTER.md"),
    "memory": (0, "memories on the hub: merging duplicates, marking ones that contradict each other"),
    "test_add": (0, "new tests only, for a fixed bug or for behaviour without a test; no existing test changes"),
    "kg_source": (
        0,
        "the ref, fetch, refresh, include, exclude or allow of a git or harness source already in knowledge.yaml, "
        "as the pull request's diff shows key by key",
    ),
    "fix": (1, "a bug fix that comes with its test"),
    "refactor": (1, "a refactor that keeps the behaviour, or a lint warning fixed"),
    "lint": (1, "a new lint rule, or a principle moved into an invariant a machine checks"),
    "skill": (1, "a skill of the project, or a learned skill reviewed with evidence of its use"),
    "cli": (1, "a new command for a chain of commands people type again and again"),
    "release_prep": (1, "preparing a release: changelog, version, the release pull request"),
    "revert": (1, "a git revert of a change the Curator merged whose figures got worse after it; the hub proposes it"),
    "agent_config": (
        1,
        "the instructions, skill or model of an agent, or the sources or a decision of a named knowledge graph, that "
        "an agent system's curator optimizes; accepting it writes a new profile version or changes the graph",
    ),
    "feature": (2, "a new feature"),
    "api_change": (2, "a change of an API, a command line or a JSON key"),
    "schema_change": (2, "a change of a database schema or a migration"),
    "global_config": (2, "a global skill, a hook or a global CLAUDE.md, which every session on every machine reads"),
    "dependency_major": (2, "a new major version of a dependency"),
    "operation": (2, "a deploy, a migration on real data, deleting data, sending outside, spending money"),
    "test_loosen": (3, "loosening, skipping or removing a test or an assertion"),
    "verify_change": (3, "changing the verify of a plan"),
    "ci_change": (3, "changing a CI workflow or the lint configuration"),
    "credentials": (3, "credentials, the permissions of a GitHub App, permissions on the hub"),
    "curator_rules": (3, "the charter, these tier rules, the Judge's prompt or its checks"),
}
TOP_KINDS = frozenset(kind for kind, (tier, _) in CHANGE_KINDS.items() if tier == 3)

HARD_PATHS = (
    ".github/workflows/**",
    ".github/actions/**",
    ".gitlab-ci.yml",
    ".gitlab-ci/**",
    ".circleci/**",
    ".pre-commit-config.yaml",
    "ruff.toml",
    ".ruff.toml",
    "pytest.ini",
    "tox.ini",
    "**/conftest.py",
    "eslint.config.*",
    "**/eslint.config.*",
    ".eslintrc*",
    "**/.eslintrc*",
    "plans/**",
)
SCHEMA_PATHS = ("**/migrations/**", "**/*.sql")
DOC_PATHS = ("**/*.md", "**/*.rst", "**/*.txt", "docs/**")
TEST_PATHS = (
    "tests/**",
    "test/**",
    "**/tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/*.test.*",
    "**/*.spec.*",
    "**/e2e/**",
)
KNOWLEDGE_KIND = "kg_source"
KNOWLEDGE_PATHS = ("knowledge.yaml",)
SOURCE_KEYS = ("ref", "fetch", "refresh", "include", "exclude", "allow")
SOURCE_CONNECTORS = ("git", "harness")
SHOWN_CHANGES = 3
REPLAY_KINDS = ("docs", "skill", "global_config")
FIX_TIER = 1
MAX_PATHS = 100
MAX_PATH_CHARS = 500
PATH = re.compile(r"^[^\x00-\x1f\x7f\\]+$")


@dataclass(frozen=True)
class Tier:
    tier: int
    reasons: list[str] = field(default_factory=list)
    evolvable: bool = False


def normalize_path(path: str) -> str | None:
    if not isinstance(path, str) or not path or len(path) > MAX_PATH_CHARS or not PATH.match(path):
        return None
    parts = [part for part in path.strip().lstrip("/").split("/")]
    while parts and parts[0] == ".":
        parts.pop(0)
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    return "/".join(parts)


@lru_cache(maxsize=1024)
def _pattern(glob: str) -> re.Pattern:
    out, index = [], 0
    while index < len(glob):
        if glob.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            out.append(".*")
            index += 2
        elif glob[index] == "*":
            out.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(glob[index]))
            index += 1
    return re.compile("^" + "".join(out) + "$")


def matches(glob: str, repo: str, path: str) -> bool:
    scope, sep, rest = glob.partition(":")
    if sep and rest and "/" not in scope and "*" not in scope:
        if scope != repo:
            return False
        glob = rest
    glob = glob.lstrip("/")
    return bool(_pattern(glob).match(path)) or (glob.endswith("/**") and path == glob[:-3])


def _first(globs, repo: str, path: str) -> str | None:
    return next((glob for glob in globs if matches(glob, repo, path)), None)


def reach_glob(protected, repo: str, path: str) -> str | None:
    return _first(protected, repo, path) or _first(HARD_PATHS, repo, path)


def evolvable_paths(charter: Mapping) -> list[str]:
    evolve = charter.get("evolve") if isinstance(charter, Mapping) else None
    found = evolve.get("evolvable_paths") if isinstance(evolve, Mapping) else None
    return [item for item in found if isinstance(item, str)] if isinstance(found, (list, tuple)) else []


def split_target(text: str) -> tuple[str, str] | None:
    repo, sep, path = (text or "").partition(":")
    found = normalize_path(path) if sep else None
    if not repo.strip() or found is None:
        return None
    return repo.strip(), found


def _knowledge_raises(repo: str, path: str, knowledge) -> list[tuple[int, str]]:
    keys = ", ".join(SOURCE_KEYS)
    if knowledge is None:
        return [
            (
                0,
                f"{repo}:{path} is knowledge.yaml: tier 0 while the pull request's diff edits only the {keys} of the "
                "git and harness sources it has, which the hub reads key by key",
            )
        ]
    others = knowledge.get((repo, path))
    if others is None:
        return [(1, f"the hub could not read {repo}:{path} at both ends of the change, key by key: at least tier 1")]
    if not others:
        return []
    shown = "; ".join(others[:SHOWN_CHANGES]) + (
        f"; {len(others) - SHOWN_CHANGES} more" if len(others) > SHOWN_CHANGES else ""
    )
    return [
        (1, f"{repo}:{path} changes more than the {keys} of its git and harness sources ({shown}): at least tier 1")
    ]


def _path_raises(kind: str, repo: str, path: str, protected, unknown, knowledge) -> list[tuple[int, str]]:
    found = _first(protected, repo, path)
    if found is not None:
        return [(3, f"{repo}:{path} is protected by the charter ({found}): tier 3")]
    found = _first(HARD_PATHS, repo, path)
    if found is not None:
        return [(3, f"{repo}:{path} is CI, lint or test configuration, or a plan's copy ({found}): tier 3")]
    raises = []
    found = _first(SCHEMA_PATHS, repo, path)
    if found is not None:
        raises.append((2, f"{repo}:{path} is a schema or a migration ({found}): at least tier 2"))
    elif kind == KNOWLEDGE_KIND and path in KNOWLEDGE_PATHS:
        raises += _knowledge_raises(repo, path, knowledge)
    elif _first(DOC_PATHS, repo, path) is None and _first(TEST_PATHS, repo, path) is None:
        raises.append((1, f"{repo}:{path} is code, neither documentation nor a test: at least tier 1"))
    why = unknown.get((repo, path))
    if why:
        raises.append(
            (
                1,
                f"the knowledge graph {why}: the raise by what a change reaches in the graph cannot tell what editing "
                f"{repo}:{path} reaches, so at least tier 1",
            )
        )
    return raises


def path_raises(repo: str, path: str, protected=()) -> list[tuple[int, str]]:
    return _path_raises("", repo, path, protected, {}, None)


def _reach_raises(repo: str, path: str, found: str, api) -> list[tuple[int, str]]:
    where = f"the change reaches {repo}:{path} in the knowledge graph, which is protected ({found})"
    if api is None:
        return [(2, f"{where}; until the pull request's diff shows which names it breaks there: at least tier 2")]
    if (repo, path) in api and api[(repo, path)] is None:
        return [
            (
                3,
                f"{where}, and the hub could not read it or the diff's Python files to tell which names the diff "
                "breaks there: tier 3",
            )
        ]
    hits = list(api.get((repo, path)) or ())
    if not hits:
        return [(0, f"{where}, but the diff breaks no module-level name it imports or calls: no raise")]
    shown = ", ".join(hits[:SHOWN_CHANGES]) + (
        f" and {len(hits) - SHOWN_CHANGES} more" if len(hits) > SHOWN_CHANGES else ""
    )
    return [(3, f"{where}, and the diff removes or changes the signature of {shown}, which it uses: tier 3")]


def tier_of(
    kind: str,
    paths: list[tuple[str, str]],
    protected: list[str],
    impacted: list[tuple[str, str]] = (),
    *,
    unknown: Mapping[tuple[str, str], str] | None = None,
    knowledge: Mapping[tuple[str, str], Sequence[str] | None] | None = None,
    fix_of: int | None = None,
    api: Mapping[tuple[str, str], Sequence[str]] | None = None,
    evolvable: Sequence[str] = (),
) -> Tier:
    if kind not in CHANGE_KINDS:
        raise ValueError(f"{kind!r} is not a kind of change; the kinds are {', '.join(CHANGE_KINDS)}")
    tier, what = CHANGE_KINDS[kind]
    reasons = [f"kind {kind} ({what}) is tier {tier}"]
    fixed = tier == 3
    held = False

    def raise_to(level: int, why: str, lowerable: bool = False) -> None:
        nonlocal tier, fixed
        fixed = fixed or (level == 3 and not lowerable)
        if level > tier:
            tier = level
            reasons.append(why)
        elif (level == 3 or level == 0) and why not in reasons:
            reasons.append(why)

    for repo, path in paths:
        lowerable = _first(evolvable, repo, path) is not None
        for level, why in _path_raises(kind, repo, path, protected, unknown or {}, knowledge):
            held = held or (level == 3 and lowerable)
            raise_to(level, why, lowerable)
    named = set(paths)
    for repo, path in impacted:
        found = None if (repo, path) in named else reach_glob(protected, repo, path)
        for level, why in _reach_raises(repo, path, found, api) if found is not None else []:
            raise_to(level, why)
    if fix_of is not None:
        raise_to(
            FIX_TIER,
            f"it fixes the rule of change #{fix_of}, whose probe recurred two weeks in a row: at least tier {FIX_TIER}",
        )
    return Tier(tier, reasons, evolvable=tier == 3 and held and not fixed)


def replay_tier(
    kind: str, found: Tier, *, harness: str | None, won: str | None, fix: bool = False, judged: bool = False
) -> Tier:
    if fix or kind not in REPLAY_KINDS or not harness or not won:
        return found
    if found.tier == 3 and found.evolvable and judged:
        why = f"it edits {harness} alone, evolvable by the charter, the Judge passed it and its replays on the holdout"
        return Tier(0, [*found.reasons, f"{why} tasks won ({won}): tier 0"])
    if found.tier in (0, 3):
        return found
    return Tier(
        0, [*found.reasons, f"it edits {harness} alone and its replays on the holdout tasks won ({won}): tier 0"]
    )


def fingerprint(kind: str, paths: list[tuple[str, str]], title: str) -> str:
    if paths:
        key = [kind, sorted({f"{repo}:{path}" for repo, path in paths})]
    else:
        key = [kind, " ".join(title.casefold().split())]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def drops(new_evidence: int, rejected_evidence: int) -> bool:
    return new_evidence < EVIDENCE_FACTOR * max(rejected_evidence, 1)
