"""Merged pull requests that name a Curator finding as fixed: read from each GitHub repo of a project that has findings,
and recorded on the finding, so what earlier nights found shows it fixed with its pull request (docs/curator.md)."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.forges import github_target
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.merge.models.pulls import Truncated
from evo_agents.hub.server.merge.service import pulls
from evo_agents.hub.server.runs.models.earlier import FixedBy
from evo_agents.hub.tables import core as tables
from evo_agents.infra.times import instant

log = logging.getLogger(__name__)

RESOLVED = re.compile(
    r" {0,3}(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?):? +curator +findings? +"
    r"(?P<numbers>#\d{1,18}(?:(?:, *| *& *| */ *| +and +|, +and +)#\d{1,18})*)\.? *",
    re.IGNORECASE,
)
FENCE = re.compile(r" {0,3}(```|~~~)")
NUMBER = re.compile(r"#(\d{1,18})")
REVERT = re.compile(r"\s*revert\b", re.IGNORECASE)
READ_OVERLAP = timedelta(minutes=10)
MAX_NAMED = 50
READ_PAGES = 50


@dataclass(frozen=True)
class Watched:
    project_id: int
    owner: str
    name: str
    default_branch: str | None

    @property
    def repo(self) -> str:
        return f"{self.owner}/{self.name}"


def unfenced_lines(text: str) -> list[str]:
    found, fence = [], None
    for line in text.splitlines():
        if opened := FENCE.match(line):
            fence = opened.group(1) if fence is None else (None if opened.group(1) == fence else fence)
        elif fence is None:
            found.append(line)
    return found


def named(texts: Iterable[str | None]) -> set[int]:
    found: set[int] = set()
    for text in texts:
        for line in unfenced_lines(text or ""):
            if match := RESOLVED.fullmatch(line):
                found.update(int(number) for number in NUMBER.findall(match.group("numbers")))
    return set(sorted(found)[:MAX_NAMED])


def _text(value) -> str | None:
    return value if isinstance(value, str) else None


def default_branch_of(pull: dict, fallback: str | None) -> str | None:
    base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
    repo = base.get("repo") if isinstance(base.get("repo"), dict) else {}
    return _text(repo.get("default_branch")) or fallback


def merged_into_default(pull: dict, fallback: str | None = None) -> bool:
    base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
    default = default_branch_of(pull, fallback)
    merged = _text(pull.get("merged_at")) is not None
    return merged and default is not None and _text(base.get("ref")) == default


async def record(
    conn: AsyncConnection, project_id: int, repo: str, pull: dict, messages: Iterable[str | None] = ()
) -> list[int]:
    title, number, merged_at = _text(pull.get("title")) or "", pull.get("number"), _text(pull.get("merged_at"))
    if type(number) is not int or merged_at is None or REVERT.match(title):
        return []
    ids = named([title, _text(pull.get("body")), *messages])
    if not ids:
        return []
    f, x = tables.findings, tables.finding_fixes
    known = select(f.c.id).where(f.c.project_id == project_id, f.c.id.in_(ids))
    rows = [
        {
            "project_id": project_id,
            "finding_id": finding_id,
            "repo": repo,
            "number": number,
            "url": _text(pull.get("html_url")),
            "merge_sha": _text(pull.get("merge_commit_sha")),
            "merged_at": instant(merged_at),
        }
        for finding_id in (await conn.execute(known)).scalars()
    ]
    if not rows:
        return []
    query = insert(x).values(rows).on_conflict_do_nothing(constraint="finding_fixes_pull_key").returning(x.c.finding_id)
    return sorted((await conn.execute(query)).scalars())


async def fixes_of(conn: AsyncConnection, project_id: int, ids: list[int]) -> dict[int, list[FixedBy]]:
    if not ids:
        return {}
    x = tables.finding_fixes
    query = (
        select(x.c.finding_id, x.c.repo, x.c.number, x.c.url, x.c.merged_at)
        .where(x.c.project_id == project_id, x.c.finding_id.in_(ids))
        .order_by(x.c.merged_at, x.c.id)
    )
    found: dict[int, list[FixedBy]] = {}
    for row in await conn.execute(query):
        found.setdefault(row.finding_id, []).append(
            FixedBy(repo=row.repo, number=row.number, url=row.url, merged_at=row.merged_at)
        )
    return found


async def watched(conn: AsyncConnection) -> list[Watched]:
    r, f = tables.project_repos, tables.findings
    query = (
        select(r.c.project_id, r.c.origin, r.c.default_branch)
        .where(r.c.origin.is_not(None), exists().where(f.c.project_id == r.c.project_id))
        .order_by(r.c.project_id, r.c.name)
    )
    found: dict[tuple[int, str, str], Watched] = {}
    for row in await conn.execute(query):
        target = github_target(row.origin)
        if target is not None:
            key = (row.project_id, target.owner.lower(), target.name.lower())
            found.setdefault(key, Watched(row.project_id, target.owner, target.name, row.default_branch))
    return list(found.values())


async def _read(app: GitHubApp, item: Watched, since: datetime, token: str) -> list[tuple[dict, list[str]]]:
    found = []
    for pull in await pulls.updated_pulls(app, token, item.owner, item.name, since, pages=READ_PAGES):
        if not merged_into_default(pull, item.default_branch) or type(pull.get("number")) is not int:
            continue
        commits = await pulls.pull_commits(app, token, item.owner, item.name, pull["number"])
        messages = [
            _text(commit.get("message")) for entry in commits if isinstance(commit := entry.get("commit"), dict)
        ]
        found.append((pull, [message for message in messages if message]))
    return found


async def _read_until(conn: AsyncConnection, item: Watched, until: datetime) -> None:
    c = tables.finding_fix_reads
    values = {"project_id": item.project_id, "repo": item.repo, "read_until": until, "read_at": datetime.now(UTC)}
    query = insert(c).values(**values)
    await conn.execute(query.on_conflict_do_update(index_elements=[c.c.project_id, c.c.repo], set_=values))


def _outcomes(items: int, recorded: int, **counts: int) -> dict:
    return {"repos": items, "recorded": recorded, **counts}


async def read_fixes(engine: AsyncEngine, app: GitHubApp | None) -> dict:
    if app is None:
        return _outcomes(0, 0, read_in_full=0, cursor_initialised=0, page_cap_hit=0, api_error=0)
    c = tables.finding_fix_reads
    async with engine.connect() as conn:
        items = await watched(conn)
        cursors = {(row.project_id, row.repo): row.read_until for row in await conn.execute(select(c))}
    recorded = read_in_full = cursor_initialised = page_cap_hit = api_error = 0
    error_kinds: dict[str, int] = {}
    for item in items:
        started = datetime.now(UTC)
        since = cursors.get((item.project_id, item.repo))
        if since is None:
            async with engine.begin() as conn:
                await _read_until(conn, item, started)
            cursor_initialised += 1
            continue
        try:
            read = partial(_read, app, item, since - READ_OVERLAP)
            found = await pulls.with_token(app, item.owner, item.name, "merged", read)
        except (GitHubUnavailable, GitHubRefused) as exc:
            log.warning("pull requests naming findings not read", extra={"repo": item.repo, "why": str(exc)})
            if isinstance(exc, Truncated):
                page_cap_hit += 1
            else:
                api_error += 1
                error_kinds[type(exc).__name__] = error_kinds.get(type(exc).__name__, 0) + 1
            continue
        async with engine.begin() as conn:
            for pull, messages in found:
                fixed = await record(conn, item.project_id, item.repo, pull, messages)
                if fixed:
                    log.info("findings a merged pull request fixes recorded", extra={"repo": item.repo, "ids": fixed})
                recorded += len(fixed)
            await _read_until(conn, item, started)
        read_in_full += 1
    counts = {
        "read_in_full": read_in_full,
        "cursor_initialised": cursor_initialised,
        "page_cap_hit": page_cap_hit,
        "api_error": api_error,
    }
    log.info(
        "finding fixes read", extra={"repos": len(items), "recorded": recorded, **counts, "error_kinds": error_kinds}
    )
    return _outcomes(len(items), recorded, **counts)
