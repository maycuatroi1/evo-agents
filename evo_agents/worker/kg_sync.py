"""Keeps the knowledge graphs of the worker's night-shift projects fresh on the hub (docs/workers.md)."""

from __future__ import annotations

import contextlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from evo_agents.hub.client import Hub, HubError
from evo_agents.hub.kg.client.push import worker_routes
from evo_agents.hub.kg.client.sync import HubSync, UnreadRuns
from evo_agents.hub.redact import redact
from evo_agents.hub.runs import core as runs
from evo_agents.infra.files import JsonFile
from evo_agents.infra.git import NO_PROMPT, Git, GitError, GitFailed, GitTimeout, GitUnavailable
from evo_agents.kg.project import Project, ProjectError, load_project_at
from evo_agents.kg.sync import SyncResult

ENABLED_VARIABLE = "EVO_WORKER_KG_SYNC"
EVERY_VARIABLE = "EVO_WORKER_KG_SYNC_SECONDS"
KG_SYNC_EVERY = 900.0
FETCH_TIMEOUT = 120.0
GIT_TIMEOUT = 60.0
ORIGIN_REF = re.compile(r"^origin/(?P<branch>[^\s~^:?*\[\\]+)$")


def enabled(env: Mapping[str, str]) -> bool:
    return (env.get(ENABLED_VARIABLE) or "").strip().lower() not in ("off", "0", "false", "no")


def every(env: Mapping[str, str]) -> float:
    try:
        value = float(env.get(EVERY_VARIABLE) or KG_SYNC_EVERY)
    except ValueError:
        value = KG_SYNC_EVERY
    return max(value, 1.0)


def kg_dir(root: Path) -> Path:
    return root / "kg"


def load_state(root: Path) -> dict:
    try:
        data = json.loads((kg_dir(root) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _now() -> str:
    return datetime.now(UTC).isoformat()


class GitProblem(GitError, RuntimeError):
    pass


class Checkout(Git):
    def __init__(self, repo: Path):
        super().__init__(repo, timeout=GIT_TIMEOUT, env=NO_PROMPT)

    def fail(self, error: GitError) -> BaseException:
        if isinstance(error, GitTimeout):
            return GitProblem(f"git {error.command} timed out after {error.timeout:g}s in {self.directory}")
        if isinstance(error, GitUnavailable):
            return GitProblem(f"git cannot run: {error.cause}")
        lines = error.stderr.strip().splitlines() if isinstance(error, GitFailed) else []
        code = error.returncode if isinstance(error, GitFailed) else "?"
        return GitProblem(f"git {error.command} failed in {self.directory}: {lines[-1] if lines else f'exit {code}'}")


def default_branch(repo: Path) -> str:
    with contextlib.suppress(GitProblem):
        name = Checkout(repo).out("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").strip()
        if name.startswith("origin/") and len(name) > len("origin/"):
            return name[len("origin/") :]
    return "main"


def clone(origin: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    Checkout(dest.parent).out(
        "clone",
        "--quiet",
        "--no-checkout",
        "--filter=blob:none",
        "--",
        origin,
        dest.name,
        timeout=FETCH_TIMEOUT,
    )


def fetch(repo: Path, branch: str) -> None:
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    Checkout(repo).out("fetch", "--quiet", "--no-tags", "origin", refspec, timeout=FETCH_TIMEOUT)


def resolves(repo: Path, ref: str) -> bool:
    try:
        Checkout(repo).out("rev-parse", "--verify", "--quiet", f"refs/remotes/{ref}^{{commit}}")
    except GitProblem:
        return False
    return True


def shown(repo: Path, ref: str, path: str) -> str:
    return Checkout(repo).out("show", f"{ref}:{path}")


def cut(text: str, secrets: tuple[str | None, ...] = ()) -> str:
    line = " ".join(redact(str(text), secrets).split()) or "unknown error"
    limit = runs.KG_SYNC_ERROR_CHARS
    return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."


@dataclass
class View:
    project: Project
    checkouts: dict[str, Path]
    harness: Path
    missing: dict[str, str] = field(default_factory=dict)
    stale: str | None = None


def shown_if_present(repo: Path, ref: str, path: str) -> str | None:
    try:
        Checkout(repo).out("cat-file", "-e", f"{ref}:{path}")
    except GitProblem:
        return None
    return shown(repo, ref, path)


def _local_matches(checkout: Path, project: str) -> bool:
    try:
        manifest = yaml.safe_load((checkout / "harness.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return False
    if not isinstance(manifest, dict):
        return False
    hub = manifest.get("hub")
    if isinstance(hub, dict) and hub.get("project") == project:
        return True
    kfile = checkout / str(manifest.get("knowledge_file") or "knowledge.yaml")
    try:
        knowledge = yaml.safe_load(kfile.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return manifest.get("name") == project
    return isinstance(knowledge, dict) and knowledge.get("project") == project


def _harness_text(checkout: Path, project: str) -> tuple[str, str, dict, dict, str | None] | None:
    branch = default_branch(checkout)
    ref = f"origin/{branch}"
    stale = None
    try:
        fetch(checkout, branch)
    except GitProblem as exc:
        if not resolves(checkout, ref):
            raise
        stale = f"{exc}: read knowledge.yaml at the last fetched {ref}"
    manifest_text = shown_if_present(checkout, ref, "harness.yaml")
    if manifest_text is None:
        return None
    manifest = yaml.safe_load(manifest_text) or {}
    if not isinstance(manifest, dict):
        return None
    knowledge_text = shown_if_present(checkout, ref, str(manifest.get("knowledge_file") or "knowledge.yaml"))
    if knowledge_text is None:
        return None
    knowledge = yaml.safe_load(knowledge_text) or {}
    if not isinstance(knowledge, dict) or knowledge.get("project") != project:
        return None
    return knowledge_text, ref, manifest, knowledge, stale


def view_manifest(manifest: dict, checkouts: dict[str, Path]) -> dict:
    repos = []
    for repo in manifest.get("repos") or []:
        if not isinstance(repo, dict):
            continue
        entry = {key: value for key, value in repo.items() if key != "path"}
        if isinstance(repo.get("name"), str) and repo["name"] in checkouts:
            entry["path"] = str(checkouts[repo["name"]])
        repos.append(entry)
    shown = {key: value for key, value in manifest.items() if key != "workspace"}
    return {**shown, "repos": repos, "knowledge_file": str(manifest.get("knowledge_file") or "knowledge.yaml")}


def managed_checkouts(
    root: Path, project: str, manifest: dict, knowledge: dict, checkouts: dict[str, Path], lock: Callable
) -> tuple[dict[str, Path], dict[str, str]]:
    repos = {repo["name"]: repo for repo in manifest.get("repos") or [] if isinstance(repo, dict) and repo.get("name")}
    found, missing = dict(checkouts), {}
    for source in knowledge.get("sources") or []:
        if not isinstance(source, dict) or source.get("connector") != "git" or skipped_reason(source, set(repos)):
            continue
        name = source["repo"]
        if name in found or name in missing:
            continue
        origin = repos[name].get("origin")
        if not isinstance(origin, str) or not origin.startswith("https://"):
            missing[name] = "harness.yaml gives it no https:// origin to clone"
            continue
        if any(Path(part).name != part or part in ("", ".", "..") or part.startswith("-") for part in (project, name)):
            missing[name] = "its name is not one directory's, to clone it under"
            continue
        dest = kg_dir(root) / "checkouts" / project / name
        try:
            with lock(dest):
                if not (dest / ".git").exists():
                    clone(origin, dest)
        except GitProblem as exc:
            missing[name] = f"cloning its origin: {exc}"
            continue
        found[name] = dest
    return found, missing


def _write(view: Path, relative: str, text: str) -> None:
    path = view / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_view(root: Path, project: str, checkouts: dict[str, Path], lock: Callable) -> View:
    candidates = [c for c in sorted(set(checkouts.values())) if (c / "harness.yaml").is_file()]
    candidates.sort(key=lambda c: (not _local_matches(c, project), str(c)))
    first_git_error: GitProblem | None = None
    for checkout in candidates:
        try:
            with lock(checkout):
                found = _harness_text(checkout, project)
        except GitProblem as exc:
            if first_git_error is None:
                first_git_error = exc
            continue
        if found is None:
            continue
        knowledge_text, ref, manifest, knowledge, stale = found
        view = kg_dir(root) / "harness" / project
        checkouts, missing = managed_checkouts(root, project, manifest, knowledge, checkouts, lock)
        manifest = view_manifest(manifest, checkouts)
        _write(view, "harness.yaml", yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True))
        _write(view, manifest["knowledge_file"], knowledge_text)
        ontology = knowledge.get("ontology")
        if isinstance(ontology, str) and ontology:
            relative = str(Path(manifest["knowledge_file"]).parent / ontology)
            _write(view, relative, shown(checkout, ref, relative))
        return View(load_project_at(view, kg_dir(root) / "home"), checkouts, checkout, missing, stale)
    if first_git_error is not None:
        raise first_git_error
    raise ProjectError(
        f"no checkout of the harness of project {project} on this worker: a checkout of the project with "
        "harness.yaml at its root, whose knowledge.yaml names the project at origin's default branch"
    )


@dataclass
class SourceState:
    source: str
    status: str = "ok"
    error: str | None = None
    ref: str | None = None
    commit: str | None = None
    behind: int | None = None
    checked_at: str | None = None
    read_at: str | None = None
    pushed_at: str | None = None
    pushed: int = 0

    def report(self) -> dict:
        return {key: value for key, value in self.__dict__.items() if value is not None}

    @classmethod
    def from_json(cls, data) -> SourceState | None:
        if not isinstance(data, dict) or not isinstance(data.get("source"), str):
            return None
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


@dataclass
class ProjectState:
    project: str
    checked_at: str | None = None
    error: str | None = None
    sources: dict[str, SourceState] = field(default_factory=dict)

    def report(self) -> dict:
        shown = {"project": self.project, "checked_at": self.checked_at or _now()}
        if self.error:
            shown["error"] = self.error
        shown["sources"] = [state.report() for _, state in sorted(self.sources.items())]
        return shown

    def to_json(self) -> dict:
        return {
            "project": self.project,
            "checked_at": self.checked_at,
            "error": self.error,
            "sources": {sid: state.__dict__ for sid, state in sorted(self.sources.items())},
        }

    @classmethod
    def from_json(cls, project: str, data) -> ProjectState:
        data = data if isinstance(data, dict) else {}
        found = cls(project, data.get("checked_at"), data.get("error"))
        for sid, raw in (data.get("sources") or {}).items() if isinstance(data.get("sources"), dict) else ():
            state = SourceState.from_json(raw)
            if state is not None and state.source == sid:
                found.sources[sid] = state
        return found


def shown_state(root: Path) -> list[dict]:
    return [ProjectState.from_json(name, raw).report() for name, raw in sorted(load_state(root).items())]


def status_lines(projects: list[dict]) -> list[str]:
    lines = []
    for project in projects:
        failed = f", failed: {project['error']}" if project.get("error") else ""
        lines.append(f"graph of {project['project']}: looked at {project.get('checked_at') or 'never'}{failed}")
        for source in project.get("sources") or []:
            where = (source.get("commit") or "")[:12] or "no commit"
            behind = f", {source['behind']} behind" if source.get("behind") else ""
            error = f": {source['error']}" if source.get("error") else ""
            lines.append(f"  source {source['source']}: {source['status']} at {where}{behind}{error}")
    return lines


def skipped_reason(source: dict, harness_repos: set[str]) -> str | None:
    ref = source.get("ref")
    if source.get("path") or not source.get("repo"):
        return "a path: source is read on members' machines, which have its checkout"
    if not ref:
        return "it names no ref and reads the checkout's HEAD, which only a member's machine has"
    if not isinstance(ref, str) or ORIGIN_REF.fullmatch(ref) is None:
        return f"its ref {ref!r} is not origin/<branch>: the worker reads only a ref it can fetch"
    if source["repo"] not in harness_repos:
        return f"repo {source['repo']!r} is not in harness.yaml"
    return None


def git_sources(project: Project) -> list[dict]:
    return [src for src in project.sources() if isinstance(src, dict) and src.get("connector") == "git"]


def sync_failure(result: SyncResult) -> str | None:
    if result.ok:
        return next((w for w in result.warnings if w.startswith(("fetch failed", "fetch: true ignored"))), None)
    for found in (result.issues, [result.exception], result.stderr_tail[-1:]):
        first = next((item for item in found if item), None)
        if first:
            return str(first)
    return f"the connector ended with status {result.returncode}"


class KgSync:
    def __init__(self, root: Path, hub: Hub, *, lock: Callable | None = None, secrets: tuple[str | None, ...] = ()):
        self.root = root
        self.hub = hub
        self.lock = lock or (lambda path: contextlib.nullcontext())
        self.secrets = secrets
        self.stop = threading.Event()
        self.state = {
            name: ProjectState.from_json(name, raw) for name, raw in load_state(root).items() if isinstance(name, str)
        }
        # Replaced whole at the end of a look, so the daemon's loop can read it while a look's thread runs.
        self.reports = {name: state.report() for name, state in self.state.items()}

    def save(self) -> None:
        data = {name: state.to_json() for name, state in sorted(self.state.items())}
        JsonFile(kg_dir(self.root) / "state.json", mode=0o644, durable=False, ensure_ascii=False, indent=2).write(data)

    def report(self, projects: list[str]) -> dict:
        shown = [found for name in projects if (found := self.reports.get(name)) is not None]
        return {"projects": shown[: runs.MAX_KG_SYNC_PROJECTS]}

    def look(self, project: str, checkouts: dict[str, Path]) -> ProjectState:
        state = self.state.setdefault(project, ProjectState(project))
        state.checked_at, state.error = _now(), None
        try:
            view = write_view(self.root, project, checkouts, self.lock)
        except (ProjectError, GitProblem, OSError, yaml.YAMLError) as exc:
            state.error = cut(exc, self.secrets)
            self.save()
            self.reports[project] = state.report()
            return state
        syncer = HubSync(self.hub, view.project, routes=worker_routes(project), send_config=False, builds=False)
        try:
            self._sources(view, syncer, state)
        except HubError as exc:
            state.error = cut(f"the hub: {exc}", self.secrets)
        except Exception as exc:
            state.error = cut(f"{type(exc).__name__}: {exc}", self.secrets)
        finally:
            if state.error is None and view.stale:
                state.error = cut(view.stale, self.secrets)
            self.save()
            self.reports[project] = state.report()
        return state

    def _sources(self, view: View, syncer: HubSync, state: ProjectState) -> None:
        repos = {repo["name"] for repo in view.project.harness.repos() if isinstance(repo.get("name"), str)}
        sources = git_sources(view.project)
        for name in set(state.sources) - {src.get("id") for src in sources}:
            del state.sources[name]
        for source in sources[: runs.MAX_KG_SYNC_SOURCES]:
            if self.stop.is_set():
                break
            sid = source["id"]
            found = state.sources.setdefault(sid, SourceState(sid))
            found.checked_at, found.ref, found.pushed = _now(), source.get("ref"), 0
            reason = skipped_reason(source, repos)
            if reason is not None:
                found.status, found.error = "skipped", reason
                continue
            checkout = view.checkouts.get(source["repo"])
            if checkout is None:
                found.status = "failed"
                why = view.missing.get(source["repo"])
                found.error = cut(
                    f"no checkout of repo {source['repo']} of project {view.project.name} on this worker"
                    + (f" ({why})" if why else "")
                    + ": add it to the harness registry or to checkouts in config.json",
                    self.secrets,
                )
                continue
            source["fetch"] = True
            self._one(syncer, found, checkout)

    def _one(self, syncer: HubSync, found: SourceState, checkout: Path) -> None:
        sid = found.source
        try:
            with self.lock(checkout):
                result = syncer.sync_source(sid)
        except HubError as exc:
            if exc.status == 401:
                raise
            found.status, found.error = "failed", cut(f"the hub: {exc}", self.secrets)
            return
        except UnreadRuns as exc:
            found.status, found.error = "skipped", cut(str(exc), self.secrets)
            return
        except Exception as exc:
            found.status, found.error = "failed", cut(f"{type(exc).__name__}: {exc}", self.secrets)
            return
        cursor = syncer.cursors.get(sid)
        cursor = cursor if isinstance(cursor, dict) else {}
        found.commit, found.behind = cursor.get("commit"), cursor.get("behind")
        problem = sync_failure(result)
        found.status = "ok" if problem is None else "failed"
        found.error = None if problem is None else cut(problem, self.secrets)
        if result.ok and not result.unchanged:
            found.read_at = found.pushed_at = _now()
            found.pushed = 1
