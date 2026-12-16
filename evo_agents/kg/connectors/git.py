"""Builtin ``git`` connector: every selected file of a repo at one ref, its commit history and its pull requests.

Configuration and behaviour: docs/kg-setup.md (Sources and labels) and docs/kg.md (commits and pull requests)."""

from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import sys
from pathlib import Path

from evo_agents import __version__
from evo_agents.kg.connectors import gitcli, github
from evo_agents.kg.connectors._files import asset_item, decode, excluded, file_item, selected
from evo_agents.kg.connectors.base import ConfigError, SourceConnector
from evo_agents.kg.extract.scip_index import Scip
from evo_agents.kg.protocol import canonical_json, finalize_item, sha256
from evo_agents.kg.redact import redact_file

NOT_READ = frozenset({"refresh", "timeout", "fetch", "deletion", "credentials", "label", "code"})
MAX_TEXT_CHARS = 20_000
MAX_COMMIT_PATHS = 100


def repo_dir(ctx) -> Path:
    source = ctx.source
    if source.get("path"):
        path = Path(source["path"]).expanduser()
        if not path.is_absolute() and ctx.harness_root:
            path = ctx.harness_root / path
        return path
    if ctx.harness is None:
        raise ConfigError("a git source with repo: needs a harness")
    repo = ctx.harness.repo(source["repo"])
    if repo is None:
        raise ConfigError(f"repo {source['repo']!r} is not in harness.yaml")
    path = ctx.harness.repo_path(repo)
    if path is None:
        raise ConfigError(f"repo {source['repo']!r} has no path in harness.yaml")
    return path


def behind_now(ctx, commit: str, base: str) -> int | None:
    try:
        repo = repo_dir(ctx)
    except ValueError:
        return None
    return gitcli.behind(repo, commit, base) if repo.is_dir() else None


def _repo_entry(ctx) -> dict:
    return (ctx.harness.repo(ctx.source["repo"]) or {}) if ctx.harness and ctx.source.get("repo") else {}


@functools.cache
def _code() -> str:
    from evo_agents.kg import redact

    digest = hashlib.sha256(__version__.encode())
    for module in (sys.modules[__name__], gitcli, github, sys.modules[selected.__module__], redact):
        try:
            digest.update(Path(module.__file__).read_bytes())
        except (OSError, TypeError):
            digest.update(module.__name__.encode())
    return digest.hexdigest()


def read_input(ctx) -> str:
    entry = _repo_entry(ctx)
    config = {key: value for key, value in ctx.source.items() if key not in NOT_READ}
    parts = [_code(), config, entry.get("origin", ""), entry.get("default_branch")]
    return sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str))


def read_already(ctx) -> tuple[bool, list[str]]:
    cursor = ctx.cursor if isinstance(ctx.cursor, dict) else {}
    if not cursor.get("commit") or cursor.get("input") != read_input(ctx):
        return False, []
    try:
        repo = repo_dir(ctx)
    except ValueError:
        return False, []
    if not gitcli.is_repo(repo):
        return False, []
    ref = ctx.source.get("ref") or "HEAD"
    warnings = [m["message"] for m in _fetch(repo, ref)] if ctx.source.get("fetch") else []
    try:
        return gitcli.resolve(repo, ref) == cursor["commit"], warnings
    except gitcli.GitError:
        return False, warnings


def _fetch(repo: Path, ref: str):
    remote, _, branch = ref.partition("/")
    if remote != "origin" or not branch:
        yield {"type": "log", "level": "warning", "message": f"fetch: true ignored: ref {ref!r} is not origin/<branch>"}
        return True
    try:
        gitcli.fetch(repo, remote, branch)
    except (gitcli.GitError, OSError) as exc:
        yield {"type": "log", "level": "warning", "message": f"fetch failed, reading {ref} as the clone has it: {exc}"}
        return False
    return True


def blob_item(item_id: str, path: str, sha: str, data: bytes, *, rev_time: str, uri: str | None, assets: bool):
    text = decode(data)
    if text is None:
        return asset_item(item_id, path, rev=sha, rev_time=rev_time, uri=uri, size=len(data)) if assets else None
    text, redactions = redact_file(text, path)
    item = file_item(item_id, path, text, rev=sha, rev_time=rev_time, uri=uri)
    if redactions:
        item["props"]["redactions"] = redactions
    return item


def read_cursor(
    repo: Path, ref: str, commit: str, *, origin: str, branch: str, default: str | None, fetched: bool = True
) -> dict:
    cursor: dict = {"commit": commit, "ref": ref, "at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if fetched:
        default = default or gitcli.remote_head(repo)
        count = gitcli.behind(repo, commit, f"origin/{default}") if default else None
        if count is not None:
            cursor.update(base=f"origin/{default}", behind=count)
    else:
        # The unfetched origin/<default> is as old as the clone, so any count against it would read 0 behind.
        cursor["fetched"] = False
    url = gitcli.commit_url(origin, commit) if origin else None
    if url:
        cursor["url"] = url
        cursor["blob"] = {"branch": gitcli.web_url(origin, branch, ""), "commit": gitcli.web_url(origin, commit, "")}
    return cursor


def prior_cursor(ctx) -> dict:
    cursor = ctx.cursor if isinstance(ctx.cursor, dict) else {}
    return cursor if cursor.get("commit") and cursor.get("input") == read_input(ctx) else {}


def text_body(text: str) -> tuple[dict | None, dict[str, int]]:
    text, redactions = redact_file(text.strip(), "message.txt")
    return ({"format": "text", "text": text[:MAX_TEXT_CHARS]} if text else None), redactions


def commit_item(sid: str, repo_name: str, origin: str, commit: dict, exclude, allow) -> dict:
    paths = sorted(path for path in commit["paths"] if not excluded(path, exclude, allow))
    props = {
        "repo": repo_name,
        "sha": commit["sha"],
        "parents": commit["parents"],
        "files": len(paths),
        "paths": paths[:MAX_COMMIT_PATHS],
    }
    moved = [
        [old, new]
        for old, new in commit.get("renames") or []
        if not excluded(old, exclude, allow) and not excluded(new, exclude, allow)
    ]
    if moved:
        props["renames"] = moved[:MAX_COMMIT_PATHS]
    if commit.get("author_email"):
        props["author_email"] = commit["author_email"]
    if len(commit["parents"]) > 1:
        props["merge"] = True
    item = {
        "id": f"{sid}:commit:{commit['sha']}",
        "kind": "commit",
        "rev": commit["sha"],
        "rev_time": commit["time"],
        "rev_exact": True,
        "title": f"{repo_name}@{commit['sha'][:10]}",
        "props": props,
    }
    body, redactions = text_body(commit.get("message") or "")
    if body:
        item["body"] = body
        item["label"] = {"integrity": "U"}
    if redactions:
        props["redactions"] = redactions
    uri = gitcli.commit_url(origin, commit["sha"]) if origin else None
    if uri:
        item["uri"] = uri
    return finalize_item(item)


def rewritten(repo: Path, ref: str, since: str, commit: str) -> str | None:
    try:
        if gitcli.is_ancestor(repo, since, commit):
            return None
        why = f"{since[:10]}, the commit the last run read, is not an ancestor of {commit[:10]}"
    except gitcli.GitError:
        why = f"{since[:10]}, the commit the last run read, is not in the clone"
    return f"history of {ref} rewritten: {why}; read the whole history, so the commits only on the old one go"


def history_items(ctx, repo: Path, commit: str, repo_name: str, origin: str, prior: dict):
    exclude, allow = ctx.source.get("exclude"), ctx.source.get("allow")
    since = prior.get("commit")
    why = rewritten(repo, ctx.source.get("ref") or "HEAD", since, commit) if since else None
    if why:
        yield {"type": "log", "level": "warning", "message": why}
        since = None
    commits = gitcli.history(repo, commit, since)
    for found in commits:
        yield commit_item(ctx.source_id, repo_name, origin, found, exclude, allow)
    yield {"type": "listing", "scope": f"{ctx.source_id}:commit:", "complete": since is None, "count": len(commits)}


def pull_item(sid: str, repo_name: str, project: str, pull: dict) -> dict:
    props = {"repo": repo_name, "github": project, "number": pull["number"], "status": pull["status"]}
    props.update({key: pull[key] for key in ("head", "base", "merge_commit") if pull.get(key)})
    title = pull["title"] or f"#{pull['number']}"
    body, redactions = text_body(pull.get("body") or "")
    if redactions:
        props["redactions"] = redactions
    item = {
        "id": f"{sid}:pr:{pull['number']}",
        "kind": "pr",
        "rev": sha256(canonical_json({"title": title, "body": body, "props": props})).removeprefix("sha256:"),
        "rev_time": pull["updated"],
        "rev_exact": True,
        "title": title,
        "props": props,
        "label": {"integrity": "U"},
    }
    if body:
        item["body"] = body
    if pull.get("url"):
        item["uri"] = pull["url"]
    return finalize_item(item)


def pull_items(ctx, repo_name: str, origin: str, prior: dict):
    key = gitcli.remote_key(origin) if origin else None
    since = (prior.get("pulls") or {}).get("since") if isinstance(prior.get("pulls"), dict) else None
    kept = {"since": since} if since else None
    if not key or key[0] != "github.com" or ctx.source.get("pulls") is False or not github.enabled(ctx.env):
        return kept
    secret = github.token(ctx.env)
    if secret is None:
        yield {"type": "log", "level": "info", "message": "pulls not read: no GitHub token (GH_TOKEN, gh)"}
        return kept
    try:
        found = github.pulls(key[1], secret, since)
    except github.PullsError as exc:
        yield {"type": "log", "level": "warning", "message": f"pulls not read: {exc}"}
        return kept
    for pull in found.pulls:
        yield pull_item(ctx.source_id, repo_name, key[1], pull)
    yield {"type": "listing", "scope": f"{ctx.source_id}:pr:", "complete": False, "count": len(found.pulls)}
    if found.cut:
        shown = f"the {github.MAX_PAGES * github.PAGE} most recently updated"
        yield {"type": "log", "level": "warning", "message": f"pulls: read {shown} of {key[1]} only"}
    newest = max(filter(None, (since, found.newest)), default=None)
    return {"since": newest} if newest else None


def history_and_pulls(ctx, repo: Path, commit: str, repo_name: str, origin: str):
    prior = prior_cursor(ctx)
    yield from history_items(ctx, repo, commit, repo_name, origin, prior)
    return (yield from pull_items(ctx, repo_name, origin, prior))


class GitConnector(SourceConnector):
    name = "git"

    def features(self) -> dict:
        return {"history": True}

    def _checkout(self) -> tuple[Path, str]:
        repo = repo_dir(self.ctx)
        if not gitcli.is_repo(repo):
            raise ConfigError(f"{repo} is not a git checkout")
        return repo, self.ctx.source.get("ref") or "HEAD"

    def items(self):
        ctx = self.ctx
        repo, ref = self._checkout()
        fetched = (yield from _fetch(repo, ref)) if ctx.source.get("fetch") else True
        try:
            commit = gitcli.resolve(repo, ref)
        except gitcli.GitError as exc:
            raise ConfigError(str(exc)) from exc
        entry = _repo_entry(ctx)
        origin = entry.get("origin", "")
        branch = ctx.source.get("branch") or entry.get("default_branch") or "main"
        repo_name = ctx.source.get("repo") or repo.name
        count = yield from self._files(repo, commit, origin, branch, repo_name)
        pulls = yield from history_and_pulls(ctx, repo, commit, repo_name, origin)
        default = entry.get("default_branch")
        cursor = read_cursor(repo, ref, commit, origin=origin, branch=branch, default=default, fetched=fetched)
        yield {"type": "state", "cursor": {**cursor, "input": read_input(ctx), **({"pulls": pulls} if pulls else {})}}
        yield {"type": "listing", "scope": f"{ctx.source_id}:file:", "complete": True, "count": count}

    def _files(self, repo: Path, commit: str, origin: str, branch: str, repo_name: str):
        sid, source = self.ctx.source_id, self.ctx.source
        include, exclude, allow = source.get("include"), source.get("exclude"), source.get("allow")
        assets = source.get("assets", True)
        tree = [(sha, path) for sha, path in gitcli.ls_tree(repo, commit) if not excluded(path, exclude, allow)]
        files = [(sha, path) for sha, path in tree if selected(path, include, exclude, allow)]
        others = [(sha, path) for sha, path in tree if assets and not selected(path, include, exclude, allow)]
        times = gitcli.last_change_times(repo, commit)
        fallback_time = gitcli.commit_time(repo, commit)
        scip = Scip(source, repo)

        count = 0
        batch = 200
        for start in range(0, len(files), batch):
            chunk = files[start : start + batch]
            blobs = gitcli.cat_blobs(repo, [sha for sha, _ in chunk])
            for sha, path in chunk:
                item = blob_item(
                    f"{sid}:file:{path}",
                    path,
                    sha,
                    blobs.get(sha, b""),
                    rev_time=times.get(path, fallback_time),
                    uri=gitcli.web_url(origin, branch, path) if origin else None,
                    assets=assets,
                )
                if item is None:
                    continue
                # No commit in props: it would change every item's hash on every commit.
                item["props"]["repo"] = repo_name
                yield finalize_item(scip.annotate(item))
                count += 1
        for sha, path in others:
            uri = gitcli.web_url(origin, branch, path) if origin else None
            rev_time = times.get(path, fallback_time)
            item = asset_item(f"{sid}:file:{path}", path, rev=sha, rev_time=rev_time, uri=uri, size=0)
            item["props"]["repo"] = repo_name
            yield finalize_item(item)
            count += 1
        return count


def run(ctx):
    return iter(GitConnector(ctx))
