"""Builtin ``harness`` connector: the harness directory itself, working tree included.

Plans the hub holds come from the hub (``hub_plans``); ``history: true`` adds the commits of HEAD (docs/kg.md)."""

from __future__ import annotations

import os
from pathlib import Path

from evo_agents.harness import Harness, load_yaml
from evo_agents.kg.connectors import git, gitcli, hub_plans
from evo_agents.kg.connectors._files import (
    DEFAULT_EXCLUDE,
    asset_item,
    decode,
    file_item,
    git_blob_sha,
    matches,
    selected,
)
from evo_agents.kg.connectors.base import ConfigError, SourceConnector
from evo_agents.kg.extract.scip_index import Scip
from evo_agents.kg.ids import epoch_to_iso
from evo_agents.kg.protocol import finalize_item

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "state",
    ".claude",
    ".agents",
    ".pytest_cache",
    ".playwright-mcp",
    "proposals",
}


def harness_kind(path: str, bindings: str = "bindings") -> str | None:
    parts = path.split("/")
    name = parts[-1]
    if not name.endswith((".yaml", ".yml", ".md", ".mdx")):
        return None
    if name.endswith((".md", ".mdx")):
        return "markdown"
    if len(parts) == 1:
        return {
            "harness.yaml": "manifest",
            "contracts.yaml": "contracts",
            "knowledge.yaml": "knowledge",
            "ontology.yaml": "ontology",
        }.get(name, "registry")
    if parts[0] == "plans":
        return "plan"
    if path.startswith(bindings.strip("/") + "/"):
        return "binding"
    return "yaml"


def bindings_dir(harness: Harness | None) -> str:
    kpath = harness.knowledge_path() if harness else None
    if kpath is None or not kpath.is_file():
        return "bindings"
    data = load_yaml(kpath)
    return (data.get("bindings") if isinstance(data, dict) else None) or "bindings"


def own_entry(harness: Harness | None, root: Path, origin: str) -> dict:
    if harness is None:
        return {}
    for repo in harness.repos():
        path = harness.repo_path(repo)
        if path is not None and path.resolve() == root.resolve():
            return repo
    key = gitcli.remote_key(origin) if origin else None
    for repo in harness.repos():
        if key and gitcli.remote_key(repo.get("origin") or "") == key:
            return repo
    return {}


def walk(root: Path):
    inside = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() and not full.resolve().is_relative_to(inside):
                continue
            yield full, full.relative_to(root).as_posix()


def checkout_state(root: Path) -> tuple[set[str], dict[str, str], str]:
    clean: set[str] = set()
    times: dict[str, str] = {}
    if not gitcli.is_repo(root):
        return clean, times, ""
    try:
        head = gitcli.resolve(root, "HEAD")
        clean = gitcli.tracked_clean(root)
        times = gitcli.last_change_times(root, head)
        return clean, times, gitcli.remote_url(root)
    except gitcli.GitError:
        return clean, times, ""


def history_head(ctx, root: Path) -> str | None:
    if ctx.source.get("history") is not True or not (root / "harness.yaml").is_file() or not gitcli.is_repo(root):
        return None
    try:
        return gitcli.resolve(root, "HEAD")
    except gitcli.GitError:
        return None


def prior_history(ctx) -> dict:
    cursor = ctx.cursor if isinstance(ctx.cursor, dict) else {}
    held = cursor.get("history")
    return held if isinstance(held, dict) and held.get("commit") and held.get("input") == git.read_input(ctx) else {}


class HarnessConnector(SourceConnector):
    name = "harness"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.root = Path(ctx.source.get("path") or ctx.harness_root or ".").expanduser()
        self.head = history_head(ctx, self.root)

    def features(self) -> dict:
        return {"history": True} if self.head else {}

    def items(self):
        ctx, root, sid = self.ctx, self.root, self.ctx.source_id
        if not (root / "harness.yaml").is_file():
            raise ConfigError(f"{root} is not a harness (no harness.yaml)")
        clean, times, origin = checkout_state(root)
        entry = own_entry(ctx.harness, root, origin)
        repo_name = entry.get("name") or root.name
        branch = ctx.source.get("branch") or entry.get("default_branch") or "main"
        include, exclude = ctx.source.get("include"), ctx.source.get("exclude")
        from_hub, cursor = yield from hub_plans.read(ctx, root)
        count = yield from self._files(from_hub, clean, times, origin, branch, repo_name)
        for plan_id, plan in sorted(from_hub.items()):
            if selected(f"plans/{plan['area']}/{plan_id}.yaml", include or ["*.yaml"], exclude):
                yield hub_plans.item(sid, plan, repo_name)
                count += 1
        if self.head is not None:
            yield from git.history_items(ctx, root, self.head, repo_name, origin, prior_history(ctx))
            held = ctx.cursor if isinstance(ctx.cursor, dict) else {}
            plans = cursor if cursor is not None else {"plans": held["plans"]} if "plans" in held else {}
            cursor = {**plans, "history": {"commit": self.head, "input": git.read_input(ctx)}}
        if cursor is not None:
            yield {"type": "state", "cursor": cursor}
        yield {"type": "listing", "scope": f"{sid}:file:", "complete": True, "count": count}

    def _files(self, from_hub: dict, clean: set[str], times: dict[str, str], origin: str, branch: str, repo_name: str):
        ctx, sid = self.ctx, self.ctx.source_id
        bindings = bindings_dir(ctx.harness)
        include, exclude = ctx.source.get("include"), ctx.source.get("exclude")
        assets = ctx.source.get("assets", True)
        scip = Scip(ctx.source, self.root)
        count = 0
        for full, rel in walk(self.root):
            kind = harness_kind(rel, bindings)
            wanted = kind is not None and selected(rel, include or ["*.md", "*.mdx", "*.yaml", "*.yml"], exclude)
            if not wanted and not (assets and not matches(rel, DEFAULT_EXCLUDE + list(exclude or []))):
                continue
            if hub_plans.plan_copy(rel) in from_hub:
                continue
            data = full.read_bytes()
            rev_time = times.get(rel) if rel in clean else None
            rev_time = rev_time or epoch_to_iso(full.stat().st_mtime)
            uri = gitcli.web_url(origin, branch, rel) if origin else None
            text = decode(data) if wanted else None
            item_id, rev = f"{sid}:file:{rel}", git_blob_sha(data)
            if text is None:
                item = asset_item(item_id, rel, rev=rev, rev_time=rev_time, uri=uri, size=len(data))
            else:
                item = file_item(item_id, rel, text, rev=rev, rev_time=rev_time, uri=uri, kind=kind)
            item["props"]["repo"] = repo_name
            yield finalize_item(scip.annotate(item))
            count += 1
        return count


def run(ctx):
    return iter(HarnessConnector(ctx))
