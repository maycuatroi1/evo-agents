"""Whether the change of a deliver reached the release branch of each repo (plan delivered-means-verified, criterion
a2; the tick's step after ``github_merges``, before ``reconcile``).

A repo whose policy sets ``release_branch`` to a branch other than its target branch (``verification.releases``)
merges into the one and releases from the other, so a deliver done there is not delivered yet. For each deliver done
that a ``delivering`` use case waits on (``srs_ledger.held``), each such repo not read in the branch yet is looked up,
at most MAX_READS repos a tick, the oldest deliver first:

- the merge: the newest row of the merge queue of the deliver's plan in the repo with its commit (``after_sha``, into
  its ``target_branch``), else what ``github_merges.settled`` reads of the pull requests of the run's branch on GitHub
  (``pulls.branch_pulls``, with the workers' App) or of the merge requests updated since the run was queued on GitLab
  (with the project's forge secret);
- the branch: a merge into the release branch itself is in it; else GitHub compares the release branch with the merge
  commit (``pulls.compare_status``, behind or identical when the branch holds it), GitLab reads their merge base
  (``merge_base``, the commit itself when the branch holds it).

What it read goes in the deliver's ``detail["release"]``: for each repo the branch, the pull request (or merge
request), the merge commit and ``in``. A repo with no merge found, a forge failing or refusing, or an App not installed
leaves it waiting and the next tick reads it again; a repo read in its branch is not read again. The forges are called
outside any transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.forges import github_target
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable, Target
from evo_agents.hub.server.forge.models.gitlab import GitLabRefused, GitLabUnavailable
from evo_agents.hub.server.forge.service.secrets import forge_token
from evo_agents.hub.server.loop import github_merges, srs_ledger, verification
from evo_agents.hub.server.loop.model import DONE
from evo_agents.hub.server.loop.view import run_chains
from evo_agents.hub.server.merge.service import pulls
from evo_agents.hub.server.repo_origins import repo_origins
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

MAX_READS = 10  # repos a tick looks up on their forge
HELD = ("behind", "identical")  # how GitHub compares a commit the base branch holds with it


@dataclass(frozen=True)
class Reach:
    """A repo of a done deliver whose release branch the Loop looks for its change in."""

    deliver_id: int
    plan_id: str | None
    repo: str
    release: str
    branch: str | None  # the branch the plan run worked in
    since: datetime | None  # when the deliver's run was queued
    target: Target | None  # owner/name on GitHub; None elsewhere
    origin: str | None
    queued: tuple | None  # (target_branch, after_sha, iid) of the queue's newest merge of it


async def wanted(conn: AsyncConnection, project_id: int) -> list[Reach]:
    """The repos to look up for the done delivers ``delivering`` use cases of project ``project_id`` wait on."""
    delivers = {
        target.id: target
        for _, _, target in await srs_ledger.held(conn, project_id)
        if target is not None and target.state == DONE
    }
    if not delivers:
        return []
    releases = await verification.releases(conn, project_id, delivers.values())
    todo = []
    for deliver_id in sorted(releases):
        detail = delivers[deliver_id].detail if isinstance(delivers[deliver_id].detail, dict) else {}
        read = detail.get("release") if isinstance(detail.get("release"), dict) else {}
        todo += [
            (deliver_id, repo, branch)
            for repo, branch in sorted(releases[deliver_id].items())
            if not (isinstance(read.get(repo), dict) and read[repo].get("in") is True)
        ]
    todo = todo[:MAX_READS]
    if not todo:
        return []
    chosen = {deliver_id: delivers[deliver_id] for deliver_id, _, _ in todo}
    chains = await run_chains(conn, [row.run_id for row in chosen.values()])
    r, q = tables.runs, tables.merge_queue
    ids = sorted({run for row in chosen.values() for run in (row.run_id, chains[row.run_id][-1])})
    query = select(r.c.id, r.c.repos, r.c.queued_at, r.c.dispatched_by).where(r.c.id.in_(ids))
    runs = {row.id: row for row in await conn.execute(query)}
    found = []
    for deliver_id, repo, release in todo:
        deliver = chosen[deliver_id]
        first, run = runs.get(deliver.run_id), runs.get(chains[deliver.run_id][-1])
        if first is None or run is None:
            continue
        branch = next(
            (entry.get("branch") for entry in run.repos or [] if isinstance(entry, dict) and entry.get("repo") == repo),
            None,
        )
        origin = (await repo_origins(conn, project_id, run.dispatched_by, [repo])).get(repo)
        origin = origin.origin if origin is not None else None
        query = (
            select(q.c.target_branch, q.c.after_sha, q.c.iid)
            .where(q.c.project_id == project_id, q.c.plan_id == deliver.plan_id, q.c.repo == repo)
            .where(q.c.after_sha.is_not(None))
            .order_by(q.c.id.desc())
            .limit(1)
        )
        queued = (await conn.execute(query)).first()
        found.append(
            Reach(
                deliver_id,
                deliver.plan_id,
                repo,
                release,
                branch if isinstance(branch, str) and branch else None,
                first.queued_at,
                github_target(origin),
                origin,
                tuple(queued) if queued is not None else None,
            )
        )
    return found


async def _on_github(app: GitHubApp, reach: Reach) -> dict | None:
    target = reach.target

    async def read(token: str) -> dict | None:
        merged = None
        if reach.queued is not None:
            base, sha, number = reach.queued
        elif reach.branch and reach.since:
            own = await pulls.branch_pulls(app, token, target.owner, target.name, reach.branch)
            changes = [change for pull in own if (change := github_merges.github_change(pull, target)) is not None]
            merged = github_merges.settled(changes, reach.branch, reach.since)
            if merged is None or not merged.sha:
                return None
            base, sha, number = merged.base, merged.sha, merged.number
        else:
            return None
        held = base == reach.release or (
            await pulls.compare_status(app, token, target.owner, target.name, reach.release, sha) in HELD
        )
        return {"branch": reach.release, "pr": number, "sha": sha, "base": base, "in": held}

    return await pulls.with_token(app, target.owner, target.name, "merged", read)


async def _on_gitlab(gl, path: str, reach: Reach) -> dict | None:
    if reach.queued is not None:
        base, sha, number = reach.queued
    elif reach.branch and reach.since:
        listed = await gl.updated_merge_requests(path, reach.since, pages=github_merges.GITLAB_PAGES)
        changes = [change for mr in listed if (change := github_merges.gitlab_change(mr)) is not None]
        merged = github_merges.settled(changes, reach.branch, reach.since)
        if merged is None or not merged.sha:
            return None
        base, sha, number = merged.base, merged.sha, merged.number
    else:
        return None
    held = base == reach.release or await gl.merge_base(path, reach.release, sha) == sha
    return {"branch": reach.release, "pr": number, "sha": sha, "base": base, "in": held}


async def read_all(
    engine: AsyncEngine,
    project_id: int,
    found: Sequence[Reach],
    app: GitHubApp | None,
    sealer: Sealer | None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[tuple[Reach, dict]]:
    """What the forges say of each of ``found``; a repo no forge answers for is left out."""
    read: list[tuple[Reach, dict]] = []
    for reach in found:
        where = {"item_id": reach.deliver_id, "repo": reach.repo, "release_branch": reach.release}
        try:
            if reach.target is not None:
                got = await _on_github(app, reach) if app is not None else None
            else:
                async with engine.connect() as conn:
                    token = await forge_token(conn, sealer, project_id, reach.origin) if reach.origin else None
                if token is None:
                    continue
                async with token.gitlab(transport=transport) as gl:
                    got = await _on_gitlab(gl, token.project.path, reach)
        except (GitHubRefused, GitLabRefused) as exc:
            log.warning("the release branch of a deliver's repo could not be read", extra={**where, "why": str(exc)})
            continue
        except (GitHubUnavailable, GitLabUnavailable) as exc:
            log.info(
                "the forge did not answer for a release branch; the next tick asks", extra={**where, "why": str(exc)}
            )
            continue
        if got is not None:
            read.append((reach, got))
    return read


async def write(conn: AsyncConnection, read: Sequence[tuple[Reach, dict]]) -> int:
    """Put what was read in the delivers' ``detail["release"]``; how many repos."""
    i = tables.loop_items
    for reach, got in read:
        query = select(i.c.detail).where(i.c.id == reach.deliver_id).with_for_update()
        detail = await conn.scalar(query)
        detail = dict(detail) if isinstance(detail, dict) else {}
        release = dict(detail.get("release")) if isinstance(detail.get("release"), dict) else {}
        detail["release"] = {**release, reach.repo: got}
        await conn.execute(update(i).where(i.c.id == reach.deliver_id).values(detail=detail))
    return len(read)


async def settle(
    engine: AsyncEngine,
    project_id: int,
    app: GitHubApp | None,
    sealer: Sealer | None = None,
    gitlab_transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Read on their forges whether the changes of project ``project_id``'s done delivers reached their release
    branches (see the module); how many repos were read."""
    if app is None and sealer is None:
        return 0
    async with engine.connect() as conn:
        found = await wanted(conn, project_id)
    if not found:
        return 0
    read = await read_all(engine, project_id, found, app, sealer, gitlab_transport)
    if not read:
        return 0
    async with engine.begin() as conn:
        return await write(conn, read)


__all__ = ["MAX_READS", "Reach", "read_all", "settle", "wanted", "write"]
