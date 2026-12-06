"""The digest of a chat channel: the job hub.channel_digests, sent at the member's local time."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import bus, jobs, telegram
from evo_agents.hub.config.core import DEFAULT_WEB_TIME_ZONE
from evo_agents.hub.curator import core as curator
from evo_agents.hub.plugin.calls import core_registry
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.models import ITEM_CLOSED, NO_GRANT
from evo_agents.hub.server.notifications.repository import digests as repository
from evo_agents.hub.server.push.models import FALLBACK_ZONE
from evo_agents.hub.server.push.service import tiers as push_tiers
from evo_agents.hub.tables.areas.push import DEFAULT_DIGEST_TIMES

log = logging.getLogger(__name__)

DIGEST_GRACE = timedelta(hours=3)
DIGEST_ITEMS = 1000
CODES = 5
INBOX = "/inbox"
TITLE = "Digest: {count} notification{s}"
NO_PROJECT = "Hub"
TURNED_OFF = "the channel was turned off before its digest went out"
WORDS = {"decision": "Decisions", "proposal": "Proposals of the Curator"}


def due_slot(local_now: datetime, times, skip_weekend: bool) -> datetime | None:
    if skip_weekend and local_now.weekday() >= 5:
        return None
    opened = []
    for text in times:
        try:
            opened.append(datetime.combine(local_now.date(), curator.parse_time(text)))
        except ValueError:
            continue
    due = [slot for slot in opened if slot <= local_now < slot + DIGEST_GRACE]
    return max(due, default=None)


def digest_times(row) -> list[str]:
    found = row.digest_times if row is not None else None
    chosen = [text for text in found if isinstance(text, str)] if isinstance(found, list) else []
    return sorted(chosen) if chosen else list(DEFAULT_DIGEST_TIMES)


def kind_word(kind: str) -> str:
    if kind in WORDS:
        return WORDS[kind]
    if kind in telegram.NOTICE_WORDS:
        return telegram.NOTICE_WORDS[kind]
    for _, item in core_registry().contributions("notice_kinds"):
        if item.get("name") == kind and isinstance(item.get("title"), str) and item["title"].strip():
            return item["title"]
    return kind.replace("_", " ").capitalize()


def code_of(row) -> str | None:
    details = row.details if isinstance(row.details, dict) else {}
    group = details.get(runs.NOTICE_GROUP)
    if isinstance(group, str) and group.strip():
        return group.strip()[:40]
    number = {"decision": row.decision_id, "proposal": row.proposal_id}.get(row.kind, row.run_id)
    return f"#{number}" if number is not None else None


def summary(kind: str, rows: list) -> dict:
    projects: dict = defaultdict(lambda: defaultdict(list))
    for row in rows:
        key = row.notice_kind if row.kind == "notice" and row.notice_kind else row.kind
        projects[row.project][key].append(code_of(row))
    shown = []
    for project, kinds in projects.items():
        lines = [
            {"kind": key, "count": len(codes), "codes": list(dict.fromkeys(code for code in codes if code))}
            for key, codes in kinds.items()
        ]
        lines.sort(key=lambda line: (-line["count"], line["kind"]))
        shown.append({"project": project, "count": sum(line["count"] for line in lines), "kinds": lines})
    shown.sort(key=lambda found: (found["project"] is None, -found["count"], found["project"] or ""))
    return {"channel": kind, "count": len(rows), "projects": shown}


def title(details: dict) -> str:
    count = details.get("count", 0)
    return TITLE.format(count=count, s="" if count == 1 else "s")


def projects_of(details) -> list[str]:
    found = details.get("projects") if isinstance(details, dict) else None
    return [p["project"] for p in found or [] if isinstance(p, dict) and isinstance(p.get("project"), str)]


def _line(line: dict, coded: bool) -> str:
    said = f"- {kind_word(str(line.get('kind')))}: {line.get('count', 0)}"
    codes = [code for code in line.get("codes") or [] if isinstance(code, str)] if coded else []
    if codes:
        more = len(codes) - CODES
        said += f" ({', '.join(codes[:CODES])}{f', +{more}' if more > 0 else ''})"
    return said


def text(details, kept=frozenset()) -> str:
    lines = []
    projects = details.get("projects") if isinstance(details, dict) else None
    for project in projects if isinstance(projects, list) else []:
        if not isinstance(project, dict):
            continue
        name = project.get("project")
        lines.append(f"**{name if isinstance(name, str) else NO_PROJECT}**")
        coded = name not in kept
        lines += [_line(line, coded) for line in project.get("kinds") or [] if isinstance(line, dict)]
    return runs.clip("\n".join(lines), runs.MAX_NOTICE_BODY_BYTES)


async def _local_now(conn: AsyncConnection, zone: str | None, now: datetime, config, zones: dict) -> datetime:
    name = zone or getattr(config, "web_time_zone", None) or DEFAULT_WEB_TIME_ZONE
    if name not in zones:
        known = name
        if not await push_tiers.time_zone_known(conn, name):
            log.warning("channel digest in a time zone Postgres does not know", extra={"zone": name})
            known = FALLBACK_ZONE
        zones[name] = await repository.local_time(conn, known, now)
    return zones[name]


async def _digest(conn: AsyncConnection, row, now: datetime, config, zones: dict) -> str:
    if not row.enabled:
        failed = await repository.fail_waiting(conn, row.channel_id, TURNED_OFF)
        log.info("channel digest dropped", extra={"channel_id": row.channel_id, "failed": failed})
        return "turned_off"
    local_now = await _local_now(conn, row.time_zone, now, config, zones)
    slot = due_slot(local_now, digest_times(row), row.digest_skip_weekend is not False)
    if slot is None:
        return "not_due"
    if (row.digest_slot is not None and row.digest_slot >= slot) or not await repository.claim(
        conn, row.channel_id, slot
    ):
        return "sent"
    taken = await repository.take(conn, row.channel_id, DIGEST_ITEMS)
    await repository.fail(conn, [found.id for found in taken if not found.granted], NO_GRANT)
    await repository.fail(conn, [found.id for found in taken if found.granted and found.closed], ITEM_CLOSED)
    kept = [found for found in taken if found.granted and not found.closed]
    if not kept:
        return "empty"
    details = summary(row.kind, kept)
    carrier = await repository.stored(
        conn,
        user_id=row.user_id,
        channel_id=row.channel_id,
        title=title(details),
        body=text(details),
        details=details,
        link=INBOX,
    )
    await repository.carry(conn, [found.id for found in kept], carrier)
    await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)
    log.info(
        "channel digest stored",
        extra={"login": row.login, "channel": row.kind, "slot": slot.isoformat(), "count": len(kept)},
    )
    return "digest"


async def send(engine: AsyncEngine, *, config=None, now: datetime | None = None) -> dict:
    async with engine.begin() as conn:
        if now is None:
            now = await repository.now(conn)
        found = await repository.waiting_channels(conn)
    outcomes: Counter = Counter()
    zones: dict[str, datetime] = {}
    for row in found:
        try:
            async with engine.begin() as conn:
                outcomes[await _digest(conn, row, now, config, zones)] += 1
        except Exception:
            log.exception("a channel digest failed", extra={"login": row.login, "channel": row.kind})
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))
