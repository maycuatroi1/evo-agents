"""What the hub does with a release branch a refused landing left behind (``evo_agents.hub.releases.runs``), so that a
fix run of the same red tag, which picks the same version, never finds release/<version> taken on origin: it would
push onto it, GitHub would refuse a push that is no fast-forward, and the run would fail ``push_conflict``.

``settle_releases`` is one pass, made by the job ``hub.release_schedules`` before the landing: each release run that
the hub refused (or failed to land), that made no tag and whose cycle is open or stopped, is looked at on GitHub once
a pass, with one token of the App for the repo alone (``pulls.with_token``, use ``merge``):

- **A person merged its pull request** into the default branch, whose head is the commit the run pushed
  (``service.land.pull_problem``): the hub adopts the merge, as ``service.land.land`` would have: the lightweight tag
  ``<prefix><version>`` on the merge commit (or the tag found there already), the run kept ``tagged`` with its merge
  commit, a row of release_tags for the cycle to follow, audited as ``release.tag``. A person who merges a refused pull
  request decides what the hub would not: the test-hacking guard of the hub's own merge is not applied again. A tag
  on another commit is left alone, and a cycle stopped stays so: its owner's ``continue`` follows the tag's CI.
- **Nobody merged it** and the cycle is open again (its owner chose ``continue``): its open pull requests are closed
  and its branch deleted, when the branch still holds the commit the run pushed, so the new fix run pushes its own
  release/<version> to a free name. A stopped cycle keeps its branch and pull request for the person to read; a
  branch that moved is never touched. The hub never forces a push, never touches the default branch and never makes a
  tag but on a merge commit of a pull request of the run's own branch.

The owner's ``continue`` queues no run while such a branch holds the cycle (``service.cycles.held_by``): a person may
merge the refused pull request as they answer, and a fix run queued then pushes the same release/<version> and fails
push_conflict (run #12580). Once the branch is free (cleared, or found gone), this pass makes the cycle's next move
(``service.cycles.go_on``); a branch that a person moved stops the cycle again with what to do (``_after``).

The same pass frees the branch a release run's push found taken (``conflicts``): a run whose push of
release/<version> origin refused (push_conflict) and whose cycle retries it (``service.cycles.retry``). The branch
gone, or holding the commit a release run of the project pushed and left there (no tag made of it, its landing refused
or failed, or the run failed or cancelled: ``runs_repo.pushed_by``), its open pull requests closed and the branch
deleted: the run is queued again (``service.cycles.queue_again``). A branch at any other commit is a person's: the
cycle stops (refused) and the branch stays as it is.

A pass that GitHub failed leaves the run for the next one; one run failing leaves the others their turn.
"""

from __future__ import annotations

import logging
import re
from collections import Counter

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.releases import core as releases
from evo_agents.hub.releases import runs as release_runs
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.merge.service import pulls
from evo_agents.hub.server.releases.models.land import Landing, Refusal
from evo_agents.hub.server.releases.repository import cycles as cycles_repo
from evo_agents.hub.server.releases.repository import runs as runs_repo
from evo_agents.hub.server.releases.repository.cycles import cycle_of
from evo_agents.hub.server.releases.service.cycles import go_on, held_by, queue_again, stop_cycle
from evo_agents.hub.server.releases.service.land import (
    default_branch,
    ensure_tag,
    mark_tagged,
    owner_is_admin,
    pull_problem,
    run_event,
    save_run,
)

log = logging.getLogger(__name__)

PUSHED_TO = re.compile(r"\bto (" + re.escape(release_runs.BRANCH_PREFIX) + r"\d+\.\d+\.\d+) failed\b")  # worker's words


async def _adopt(engine: AsyncEngine, app: GitHubApp, token: str, where: tuple[str, str], row: Landing, merged: dict):
    """Tag the merge commit of ``merged``, the pull request a person merged, and keep it; ``tagged``."""
    merge = merged["merge_commit_sha"]
    await save_run(engine, row.run_id, pull_number=merged["number"])
    await ensure_tag(app, token, where, row.tag, merge)
    await mark_tagged(engine, row, merge, by_hand=True)
    return "adopted"


async def _clear(engine: AsyncEngine, app: GitHubApp, token: str, where: tuple[str, str], row: Landing, found: list):
    """Close the open pull requests of the run's branch and delete the branch, while it holds the commit the run
    pushed; ``cleared`` when something was done, else ``clean``."""
    try:
        head = (await pulls.branch_head(app, token, *where, row.branch))["sha"]
    except pulls.Refused as exc:
        if exc.status == 404:
            return "clean"
        raise
    if head != row.head_commit:
        return "kept"
    default = await default_branch(app, token, where)
    closed = []
    for item in found:
        if item.get("state") == "open" and pull_problem(item, row, default) is None:
            await pulls.update_pull(app, token, *where, item["number"], state="closed")
            closed.append(item["number"])
    deleted = await pulls.delete_branch(app, token, *where, row.branch)
    if not closed and not deleted:
        return "clean"
    text = (
        f"The hub cleared {row.branch} of {row.repo} (the commit {releases.short(row.head_commit)} release run "
        f"#{row.run_id} pushed, refused): "
        + (f"pull request {', '.join(f'#{n}' for n in closed)} closed, " if closed else "")
        + "branch deleted, so a fix run of the same version pushes its own."
    )
    async with engine.begin() as conn:
        await run_event(conn, row.run_id, {"text": text, "release_branch": "cleared"})
    log.info("release branch cleared", extra={"run_id": row.run_id, "branch": row.branch, "closed": closed})
    return "cleared"


async def _settle(engine: AsyncEngine, app: GitHubApp, token: str, where: tuple[str, str], row: Landing) -> str:
    default = await default_branch(app, token, where)
    found = await pulls.branch_pulls(app, token, *where, row.branch)
    for item in found:
        if item.get("merged_at") is None or pull_problem(item, row, default) is not None:
            continue
        merged = await pulls.pull(app, token, *where, item["number"])
        if merged.get("merged") is True and isinstance(merged.get("merge_commit_sha"), str):
            what = f"tag {row.tag} of {row.repo} on the merge commit of {row.branch}, merged by a person"
            async with engine.begin() as conn:
                said = await autonomy_gates.check(
                    conn, row.run_id, "K6", key=f"release {row.tag}", what=what, repo=row.repo
                )
            return await _adopt(engine, app, token, where, row, merged) if said.act else "held"
    return await _clear(engine, app, token, where, row, found) if row.cycle_state == "open" else "kept"


async def settle(engine: AsyncEngine, app: GitHubApp | None, row: Landing) -> str:
    """Settle the branch of release run ``row`` (see the module): adopted, cleared, clean, kept, held (the principal
    is asked first), or skipped when the hub cannot reach GitHub for it."""
    where = github_repo(row.origin) if row.origin else None
    if app is None or where is None:
        return "skipped"
    async with engine.connect() as conn:
        if not await owner_is_admin(conn, row.owner_id, row.owner, row.project):
            return "skipped"
    try:
        found = await pulls.with_token(app, *where, "merge", lambda token: _settle(engine, app, token, where, row))
    except (Refusal, GitHubUnavailable, GitHubRefused) as exc:
        log.warning("release branch not settled", extra={"run_id": row.run_id, "why": str(exc)})
        return "skipped"
    if found in ("cleared", "clean", "kept") and row.cycle_state == "open":
        await _after(engine, row, found)
    return found


async def _after(engine: AsyncEngine, row: Landing, found: str) -> None:
    """Once ``row``'s branch is settled (``found``) and still holds its open cycle's next move (``held_by``): that move
    made when the branch is free, or the cycle stopped when a person moved the branch."""
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return
        cycle = await cycle_of(conn, row.cycle_id)
        left = await held_by(conn, cycle)
        if left is None or left.run_id != row.run_id:
            return
        if found == "kept":
            reason = (
                f"{row.branch} of {row.repo} moved since release run #{row.run_id} pushed it, so the next run cannot "
                "push it: merge its pull request (the hub tags the merge) or delete the branch, then continue"
            )
            await stop_cycle(conn, row.cycle_id, reason, "refused")
            return
        if await cycles_repo.run_active(conn, row.cycle_id):
            return
        said = await go_on(conn, cycle)
        await run_event(conn, row.run_id, {"text": f"{row.branch} of {row.repo} is free again: {said}."})
    log.info("release cycle goes on after settling", extra={"run_id": row.run_id, "said": said})


async def _free(app: GitHubApp, token: str, where: tuple[str, str], engine: AsyncEngine, row, branch: str) -> str:
    """Free ``branch`` for conflicted run ``row``: ``free`` once it is gone or the hub deleted it, ``moved`` when it
    holds a commit no release run of the project left there."""
    try:
        head = (await pulls.branch_head(app, token, *where, branch))["sha"]
    except pulls.Refused as exc:
        if exc.status == 404:
            return "free"
        raise
    async with engine.connect() as conn:
        left = await runs_repo.pushed_by(conn, row.project_id, branch, head)
    if left is None:
        return "moved"
    closed = []
    for item in await pulls.branch_pulls(app, token, *where, branch):
        ours = isinstance(item.get("head"), dict) and item["head"].get("sha") == head
        if item.get("state") == "open" and ours:
            await pulls.update_pull(app, token, *where, item["number"], state="closed")
            closed.append(item["number"])
    await pulls.delete_branch(app, token, *where, branch)
    text = (
        f"The hub cleared {branch} of {row.repo} (the commit {releases.short(head)} release run #{left} left there)"
        + (f": pull request {', '.join(f'#{n}' for n in closed)} closed" if closed else "")
        + f", so release run #{row.run_id}, whose push it refused, runs again."
    )
    async with engine.begin() as conn:
        await run_event(conn, row.run_id, {"text": text, "release_branch": "cleared"})
    return "free"


async def unconflict(engine: AsyncEngine, app: GitHubApp | None, row) -> str:
    """Free the branch conflicted run ``row`` (``runs_repo.conflicted``) found taken, and queue it again (see the
    module): requeued, stopped, or skipped when the hub cannot reach GitHub for it or another release run is active."""
    branch = PUSHED_TO.search(row.error or "")
    where = github_repo(row.origin) if row.origin else None
    if app is None or where is None:
        return "skipped"
    async with engine.connect() as conn:
        if not await owner_is_admin(conn, row.owner_id, row.owner, row.project):
            return "skipped"
    if branch is None:
        found = "unnamed"
    else:
        try:
            found = await pulls.with_token(
                app, *where, "merge", lambda token: _free(app, token, where, engine, row, branch[1])
            )
        except (Refusal, GitHubUnavailable, GitHubRefused) as exc:
            log.warning("release branch not freed", extra={"run_id": row.run_id, "why": str(exc)})
            return "skipped"
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "skipped"
        newest = await runs_repo.newest_run(conn, row.cycle_id)
        if newest is None or newest.run_id != row.run_id:
            return "skipped"
        if found != "free":
            what = branch[1] if branch else "its branch"
            reason = (
                f"origin refused the push of {what} of {row.repo} by release run #{row.run_id}, and the branch holds "
                "a commit no release run of the hub left there: a person moved it; merge its pull request (the hub "
                "tags the merge) or delete the branch, then continue"
            )
            await stop_cycle(conn, row.cycle_id, reason, "refused")
            return "stopped"
        queued = await queue_again(conn, await runs_repo.release_run(conn, row.run_id))
        if queued is None:
            return "skipped"
        await run_event(conn, row.run_id, {"text": f"The hub queued run #{queued} in its place."})
    log.info("release run queued again after a push conflict", extra={"run_id": row.run_id, "queued": queued})
    return "requeued"


async def settle_releases(engine: AsyncEngine, app: GitHubApp | None) -> dict:
    """One pass of settling: each release run a landing left behind gets ``settle``, and each whose push found its
    branch taken ``unconflict``, one failing leaving the others their turn; how many ended each way."""
    async with engine.connect() as conn:
        rows = [Landing(**row._mapping) for row in await runs_repo.left_behind(conn)]
        conflicts = await runs_repo.conflicted(conn)
    outcomes: Counter = Counter()
    for row in rows:
        try:
            outcomes[await settle(engine, app, row)] += 1
        except Exception:
            log.exception("a release settling failed", extra={"run_id": row.run_id})
            outcomes["failed"] += 1
    for item in conflicts:
        try:
            outcomes[await unconflict(engine, app, item)] += 1
        except Exception:
            log.exception("a release branch freeing failed", extra={"run_id": item.run_id})
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))
