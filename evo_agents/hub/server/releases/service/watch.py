"""How the hub follows the CI of the tags of an open release cycle, a pass of the job ``hub.release_schedules`` after
its checks and its landings (``evo_agents.hub.releases.ci`` describes what it reads and decides).

Each pass, for each open cycle: first the tags of the repo under the schedule's prefix (git's ls-refs, as the check
reads them), and a tag of a version greater than every tag the cycle follows and its base tag, which a person pushed,
becomes a tag the cycle follows. Then the newest tag it follows, while its CI is pending or running: the run of the
workflow for it and, once that completed, its jobs and the logs of those that failed (``releases.service.actions``), read
outside any transaction; then, under the cycle's row lock, with the cycle still open:

- passed (success, and the job publish succeeded): the cycle is published, and its owner gets a notice of kind release
  with the version, the link of the workflow run and the version's page on PyPI;
- failed of the infrastructure alone, and run again fewer than INFRA_RERUNS times: its failed jobs run again, and the
  hub waits for that new attempt;
- failed otherwise: the failures are kept on the tag; the cycle stops when a test id failed at the tag it followed
  before too (same_test), else a fix run of the tag is queued with what is left of the cap (``releases.service.cycles.queue_run``,
  which stops the cycle on its budget instead);
- no run of the workflow NO_RUN_MINUTES after the hub began to follow the tag: the hub follows it again from now, as
  a retry of the cycle (``service.cycles.retry``, kind no_run), and once those are used up, for a CI it could not
  read, or for a run going MAX_RUN_HOURS, the cycle stops (timeout); a run that ended cancelled, or red with no job failed, stops it too (ci).

An installation that does not grant actions keeps the CI unread: the tag says why (``actions_permission``), the owner
is told once, and the deadlines still count. A red tag a fix run was not queued for (another release run was active)
gets it on a later pass. ``red_tag`` is what the check of the schedule reads of its newest tag the same way, to open a
cycle that starts with the fix of a red tag.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.releases import ci as release_ci
from evo_agents.hub.releases import core as releases
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.merge.service import pulls
from evo_agents.hub.server.releases.models.actions import NoActions
from evo_agents.hub.server.releases.models.github import TAGS, ReadFailed
from evo_agents.hub.server.releases.models.watch import Read
from evo_agents.hub.server.releases.repository import cycles as cycles_repo
from evo_agents.hub.server.releases.repository import runs as runs_repo
from evo_agents.hub.server.releases.repository import tags as tags_repo
from evo_agents.hub.server.releases.repository.cycles import cycle_of
from evo_agents.hub.server.releases.service.actions import failures, rerun_failed, run_jobs, tag_run, with_actions
from evo_agents.hub.server.releases.service.cycles import notify_release, queue_run, retry, stop_cycle
from evo_agents.hub.server.releases.service.github import read_refs
from evo_agents.infra.times import instant

log = logging.getLogger(__name__)


def _version(tag: str, prefix: str):
    return releases.tag_version(tag, prefix + "*")


async def _tags(conn: AsyncConnection, cycle_id: int, prefix: str) -> list:
    """The tags cycle ``cycle_id`` follows, oldest version first."""
    rows = await tags_repo.tags_of(conn, cycle_id)
    return sorted(rows, key=lambda row: (_version(row.tag, prefix) or (-1, -1, -1), row.id))


async def read_ci(
    app: GitHubApp,
    where: tuple[str, str],
    *,
    workflow: str,
    tag: str,
    commit: str,
    run_id: int | None = None,
    after_attempt: int | None = None,
    event: str = "push",
) -> Read:
    """What the hub reads of the CI of ``tag`` at ``commit`` (see the module); a run whose attempt is not past
    ``after_attempt`` is read as one going on. With ``event`` workflow_dispatch, ``tag`` is a release branch and the run
    the pre-tag workflow the hub dispatched there: it passes when it succeeds, with no publish job."""
    owner, name = where

    async def read(token: str) -> Read:
        found = await tag_run(
            app, token, owner, name, workflow=workflow, tag=tag, commit=commit, run_id=run_id, event=event
        )
        if found is None or not found.completed or (after_attempt and (found.attempt or 0) <= after_attempt):
            return Read(found)
        jobs = await run_jobs(app, token, owner, name, found.id)
        if event != "push" and found.conclusion == "success":
            return Read(found, jobs)
        if event == "push" and release_ci.published({"conclusion": found.conclusion}, jobs):
            return Read(found, jobs)
        return Read(found, jobs, await failures(app, token, owner, name, jobs))

    try:
        return await with_actions(app, owner, name, "ci", read)
    except NoActions as exc:
        return Read(problem=str(exc), blocked=True)
    except (GitHubRefused, GitHubUnavailable) as exc:
        return Read(problem=str(exc))


async def red_tag(app: GitHubApp, where: tuple[str, str], workflow: str, tag: str, commit: str) -> Read:
    """What the check reads of the CI of the newest tag (``read_ci``)."""
    return await read_ci(app, where, workflow=workflow, tag=tag, commit=commit)


# Following the tags a person pushed


async def _follow(engine: AsyncEngine, app: GitHubApp, where: tuple[str, str], row) -> bool:
    """Follow the newest tag of the repo under the prefix when its version is greater than every tag the cycle follows
    and its base tag; whether it did."""
    owner, name = where
    prefix = releases.tag_prefix(row.tag_pattern)
    try:
        refs = await pulls.with_token(
            app, owner, name, "tree", lambda token: read_refs(app, token, owner, name, [TAGS + prefix])
        )
    except (ReadFailed, GitHubRefused, GitHubUnavailable) as exc:
        log.info("release tags not read", extra={"cycle_id": row.id, "why": str(exc)})
        return False
    found = releases.latest_tag({ref.removeprefix(TAGS): sha for ref, sha in refs.items()}, row.tag_pattern)
    if found is None:
        return False
    async with engine.begin() as conn:
        followed = await _tags(conn, row.id, prefix)
        known = [_version(tag.tag, prefix) for tag in followed] + [_version(row.base_tag or "", prefix)]
        floor = max((item for item in known if item is not None), default=None)
        if floor is not None and _version(found[0], prefix) <= floor:  # pyright: ignore[reportOptionalOperand]
            return False
        added = await tags_repo.follow(conn, row.id, found[0], found[1])
    if added:
        log.info("release tag followed", extra={"cycle_id": row.id, "tag": found[0]})
    return added


# Deciding


def _moment(text: str | None) -> datetime | None:
    return instant(text) if text else None


def _overdue(row, tag, read: Read, now: datetime) -> str | None:
    """Why the CI of ``tag`` is overdue now, or None."""
    run = read.run
    if run is None:
        if now - tag.watched_since <= timedelta(minutes=release_ci.NO_RUN_MINUTES):
            return None
        why = f": {read.problem}" if read.problem else ""
        return (
            f"no run of {row.workflow} for {tag.tag} {release_ci.NO_RUN_MINUTES} minutes after the hub began to "
            f"follow it{why}"
        )
    started = max(_moment(run.started_at) or tag.watched_since, tag.watched_since)
    if now - started <= timedelta(hours=release_ci.MAX_RUN_HOURS):
        return None
    return (
        f"the run of {row.workflow} for {tag.tag} ({run.url or run.id}) is still going {release_ci.MAX_RUN_HOURS} "
        "hours after it started"
    )


async def _locked(conn: AsyncConnection, cycle_id: int, tag_id: int):
    """The cycle's row locked, and the tag's row once the cycle is open still; None otherwise."""
    if await cycles_repo.lock_state(conn, cycle_id) != "open":
        return None
    return await tags_repo.tag_row(conn, tag_id)


def _run_values(read: Read) -> dict:
    run = read.run
    if run is None:
        return {}
    return {
        "workflow_run_id": run.id,
        "workflow_url": run.url,
        "run_attempt": run.attempt,
        "started_at": _moment(run.started_at),
    }


async def _published(conn: AsyncConnection, row, tag, read: Read) -> str:
    await tags_repo.save_tag(conn, tag.id, ci_state="passed", problem=None, **_run_values(read))
    await cycles_repo.publish(conn, row.id)
    found = await cycle_of(conn, row.id)
    version = release_ci.tag_version_text(tag.tag, releases.tag_prefix(row.tag_pattern))
    url, pypi = read.run.url if read.run else None, release_ci.pypi_url(version)
    await notify_release(
        conn,
        found,
        event="published",
        title=f"Released {version} of {row.repo}: {tag.tag} passed its CI and is on PyPI",
        body=f"Cycle #{row.id} of the release of {row.project} published {version}.\nWorkflow run: {url}\nPyPI: {pypi}",
        run_id=tag.run_id,
        details={"tag": tag.tag, "version": version, "workflow_url": url, "pypi_url": pypi},
    )
    log.info("release published", extra={"cycle_id": row.id, "tag": tag.tag})
    return "published"


async def _blocked(conn: AsyncConnection, row, tag, read: Read) -> None:
    """Keep why the CI of ``tag`` is unread; tell the owner the first time the installation grants no actions."""
    first = read.blocked and not (tag.problem or "").startswith(release_ci.ACTIONS_PERMISSION)
    await tags_repo.save_tag(conn, tag.id, problem=releases.clip_reason(read.problem or "unread"))
    if first:
        found = await cycle_of(conn, row.id)
        await notify_release(
            conn,
            found,
            event=release_ci.ACTIONS_PERMISSION,
            title=f"The hub cannot read the CI of {tag.tag}: the App lacks actions",
            body=read.problem or "",
            run_id=tag.run_id,
            details={"tag": tag.tag, "problem": release_ci.ACTIONS_PERMISSION},
        )


async def _red(conn: AsyncConnection, row, tag) -> str:
    """What a red ``tag`` of open cycle ``row`` (its failures kept) leads to: a stop for a test that failed at the tag
    before too, else its fix run; waiting while another release run of the project is active."""
    prefix = releases.tag_prefix(row.tag_pattern)
    followed = await _tags(conn, row.id, prefix)
    before = [item for item in followed if (_version(item.tag, prefix) or ()) < (_version(tag.tag, prefix) or ())]
    if before and before[-1].ci_state == "failed":
        same = release_ci.same_tests((before[-1].failures or {}).get("ids"), (tag.failures or {}).get("ids"))
        if same:
            shown = ", ".join(same[:5]) + (f" and {len(same) - 5} more" if len(same) > 5 else "")
            reason = f"the same test failed at {before[-1].tag} and {tag.tag}, two tags in a row: {shown}"
            await stop_cycle(conn, row.id, reason, "same_test")
            return "stopped"
    busy, fixing = await runs_repo.busy_or_fixing(conn, row.id, tag.tag)
    if busy or fixing:
        return "waiting"
    if await queue_run(conn, row.id, "fix", red_tag=tag.tag) is not None:
        return "fix"
    state = await cycles_repo.state_of(conn, row.id)
    return "stopped" if state == "stopped" else "waiting"


async def _rerun(engine: AsyncEngine, app: GitHubApp, where: tuple[str, str], row, tag, read: Read) -> str | None:
    """Run the failed jobs of ``tag``'s run again, for a failure of the infrastructure alone; None when GitHub
    refused, and the failure goes on as any other."""
    try:
        await rerun_failed(app, *where, read.run.id)  # pyright: ignore[reportOptionalMemberAccess]
    except (GitHubRefused, GitHubUnavailable) as exc:
        log.warning("release jobs not run again", extra={"cycle_id": row.id, "tag": tag.tag, "why": str(exc)})
        return None
    async with engine.begin() as conn:
        if await _locked(conn, row.id, tag.id) is None:
            return "waiting"
        await tags_repo.save_tag(
            conn,
            tag.id,
            ci_state="running",
            reruns=tag.reruns + 1,
            rerun_of_attempt=read.run.attempt or 1,  # pyright: ignore[reportOptionalMemberAccess]
            watch_now=True,
            failures=read.failures,
            problem=None,
            **_run_values(read),
        )
    log.info("release jobs run again", extra={"cycle_id": row.id, "tag": tag.tag, "run": read.run.id})  # pyright: ignore[reportOptionalMemberAccess]
    return "rerun"


async def _decide(conn: AsyncConnection, row, tag, read: Read, now: datetime) -> str:
    """Under the cycle's lock: what ``read`` of open cycle ``row``'s newest ``tag`` leads to (see the module)."""
    if read.passed:
        return await _published(conn, row, tag, read)
    if read.problem:
        await _blocked(conn, row, tag, read)
    elif read.failures is None:
        await tags_repo.save_tag(
            conn, tag.id, ci_state="running" if read.run else "pending", problem=None, **_run_values(read)
        )
    if read.failures is None:
        overdue = _overdue(row, tag, read, now)
        if overdue is None:
            return "waiting"
        if (
            read.run is None
            and not read.problem
            and await retry(conn, row.id, "no_run", f"{overdue}: the hub follows its CI again from now")
        ):
            await tags_repo.watch_again(conn, tag.id, "pending")
            return "retried"
        await tags_repo.save_tag(conn, tag.id, ci_state="timeout")
        await stop_cycle(conn, row.id, overdue, "timeout")
        return "stopped"
    await tags_repo.save_tag(conn, tag.id, ci_state="failed", failures=read.failures, problem=None, **_run_values(read))
    if not read.red:
        ended = f"the run of {row.workflow} for {tag.tag} ({read.run.url or read.run.id}) ended {read.run.conclusion}"  # pyright: ignore[reportOptionalMemberAccess]
        if read.run.conclusion == "success":  # pyright: ignore[reportOptionalMemberAccess]
            ended += f" but its job {release_ci.PUBLISH_JOB} did not succeed"
        await stop_cycle(conn, row.id, f"{ended}, and no job of it failed: no fix forward answers that", "ci")
        return "stopped"
    return await _red(conn, row, await tags_repo.tag_row(conn, tag.id))


async def watch(engine: AsyncEngine, app: GitHubApp | None, row, *, now: datetime | None = None) -> str:
    """One pass of the watch of open cycle ``row`` (see the module): published, stopped, fix, rerun, followed or
    waiting."""
    where = github_repo(row.origin) if row.origin else None
    if app is None or where is None:
        return "waiting"
    followed = await _follow(engine, app, where, row)
    async with engine.connect() as conn:
        tags = await _tags(conn, row.id, releases.tag_prefix(row.tag_pattern))
    if not tags:
        return "followed" if followed else "waiting"
    tag = tags[-1]
    if tag.ci_state == "failed":  # a fix not queued yet: another release run was active
        async with engine.begin() as conn:
            locked = await _locked(conn, row.id, tag.id)
            return "waiting" if locked is None else await _red(conn, row, locked)
    if tag.ci_state not in release_ci.WATCHED:
        return "followed" if followed else "waiting"
    read = await read_ci(
        app,
        where,
        workflow=row.workflow,
        tag=tag.tag,
        commit=tag.commit,
        run_id=tag.workflow_run_id,
        after_attempt=tag.rerun_of_attempt,
    )
    if read.red and read.failures.get("infra") and tag.reruns < release_ci.INFRA_RERUNS:  # pyright: ignore[reportOptionalMemberAccess]
        rerun = await _rerun(engine, app, where, row, tag, read)
        if rerun is not None:
            return rerun
    async with engine.begin() as conn:
        locked = await _locked(conn, row.id, tag.id)
        if locked is None:
            return "waiting"
        found = await _decide(conn, row, locked, read, now or datetime.now(UTC))
    return "followed" if followed and found == "waiting" else found


async def watch_releases(engine: AsyncEngine, app: GitHubApp | None, *, now: datetime | None = None) -> dict:
    """One pass of the watch of every open cycle, one failing leaving the others their turn; how many ended each way
    but waiting."""
    async with engine.connect() as conn:
        rows = await cycles_repo.open_cycles(conn)
    outcomes: Counter = Counter()
    for row in rows:
        try:
            found = await watch(engine, app, row, now=now)
        except Exception:
            log.exception("a release watch failed", extra={"cycle_id": row.id})
            outcomes["failed"] += 1
            continue
        if found != "waiting":
            outcomes[found] += 1
    return dict(sorted(outcomes.items()))
