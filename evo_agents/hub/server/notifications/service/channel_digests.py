"""The digest of a chat channel: the job hub.channel_digests, every minute, which ``brief.send_channel_digests`` runs,
as the summary push of Today (``digests.service.today``) is the pattern of a job at a member's local time.
``docs/notifications.md`` (Digests, gathering and quiet hours of chat channels) is the design.

A notification of the digest tier on a chat channel (``channel_tiers``) is a delivery in state digest, which the job of
deliveries never takes. A pass reads the channels that hold such deliveries. For each, in a transaction of its own, it
takes the member's local time in their time zone (EVO_HUB_WEB_TIME_ZONE until they choose one; UTC, logged, for a zone
Postgres no longer knows) and the slot due then: the latest of their ``digest_times`` (DEFAULT_DIGEST_TIMES until they
choose others) that opened today at most DIGEST_GRACE ago, none on a Saturday or a Sunday while ``digest_skip_weekend``
holds (the default). A slot is claimed on the channel (``notification_channels.digest_slot``) before anything is read,
so a second pass or a second hub worker sends nothing for it, and a slot the hub missed for longer than DIGEST_GRACE
leaves what waits for the next one.

The claimed slot takes the channel's deliveries kept for its digest, at most DIGEST_ITEMS, oldest first, locked: one
of a project the member holds no grant on any more fails with NO_GRANT, and one of a decision or proposal closed since
fails with ITEM_CLOSED; the others become one notification of the
notice ``channel_digest`` to the member, of no project, read already (the Inbox holds each notification it gathers),
its title how many it gathers, its body one line a kind of notification under each project with how many and their
short codes (``text``), its link the Inbox, and one delivery on that channel alone, due now. Each delivery it takes is
then carried by that one (state carried, ``carried_by``), so no later digest takes it again. A slot with nothing left
sends nothing. The digest goes out as any delivery does: the member's quiet hours hold it on a channel they hold
(``push.service.tiers.held_until``), and the channel's class renders it as a notice. A channel turned off fails what
waits for its digest, as the job of deliveries fails what waits for it.

``text`` is the body, and ``member_channels.prepare`` writes it again for the channel it goes to: a project the
channel's clearance keeps off (``member_channels.kept_from``) shows its kinds and counts without codes.
"""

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

DIGEST_GRACE = timedelta(hours=3)  # a slot the hub could not send this long after it opened leaves it to the next
DIGEST_ITEMS = 1000  # deliveries one digest takes; the rest wait for the next slot
CODES = 5  # short codes a line names; the rest it counts
INBOX = "/inbox"
TITLE = "Digest: {count} notification{s}"
NO_PROJECT = "Hub"  # the heading of the notifications of no project
TURNED_OFF = "the channel was turned off before its digest went out"
WORDS = {"decision": "Decisions", "proposal": "Proposals of the Curator"}


# The slot


def due_slot(local_now: datetime, times, skip_weekend: bool) -> datetime | None:
    """The digest slot due at ``local_now`` (a local time without zone) for ``times`` (HH:MM): the latest that opened
    today at most DIGEST_GRACE ago, none on a weekend when ``skip_weekend``; None when none is due."""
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
    """The digest times a member chose (their preferences' ``digest_times``), else DEFAULT_DIGEST_TIMES."""
    found = row.digest_times if row is not None else None
    chosen = [text for text in found if isinstance(text, str)] if isinstance(found, list) else []
    return sorted(chosen) if chosen else list(DEFAULT_DIGEST_TIMES)


# What a digest says


def kind_word(kind: str) -> str:
    """How a line of a digest names a kind of notification: as the Inbox does, a core plugin's kind by its manifest's
    title, else its name."""
    if kind in WORDS:
        return WORDS[kind]
    if kind in telegram.NOTICE_WORDS:
        return telegram.NOTICE_WORDS[kind]
    for _, item in core_registry().contributions("notice_kinds"):
        if item.get("name") == kind and isinstance(item.get("title"), str) and item["title"].strip():
            return item["title"]
    return kind.replace("_", " ").capitalize()


def code_of(row) -> str | None:
    """The short code of one notification in a digest: the piece of work its details name (``details.group``), else
    its decision's, proposal's or run's number."""
    details = row.details if isinstance(row.details, dict) else {}
    group = details.get(runs.NOTICE_GROUP)
    if isinstance(group, str) and group.strip():
        return group.strip()[:40]
    number = {"decision": row.decision_id, "proposal": row.proposal_id}.get(row.kind, row.run_id)
    return f"#{number}" if number is not None else None


def summary(kind: str, rows: list) -> dict:
    """The details of the digest of channel kind ``kind`` gathering ``rows`` (``repository.take``): how many, and each
    project (None for no project), most first, with each kind of notification in it, most first, its count and its
    short codes, oldest first, each once."""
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
    """The projects a digest's details name."""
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
    """The body of a digest from its details: under each project in bold, one line a kind of notification with how
    many and their short codes; a project of ``kept`` (one the channel's clearance keeps off) without the codes."""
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


# The job


async def _local_now(conn: AsyncConnection, zone: str | None, now: datetime, config, zones: dict) -> datetime:
    """The local time at ``now`` in ``zone`` (the hub's web time zone when None), known zones remembered in ``zones``
    for the pass."""
    name = zone or getattr(config, "web_time_zone", None) or DEFAULT_WEB_TIME_ZONE
    if name not in zones:
        known = name
        if not await push_tiers.time_zone_known(conn, name):
            log.warning("channel digest in a time zone Postgres does not know", extra={"zone": name})
            known = FALLBACK_ZONE
        zones[name] = await repository.local_time(conn, known, now)
    return zones[name]


async def _digest(conn: AsyncConnection, row, now: datetime, config, zones: dict) -> str:
    """The digest of channel ``row`` at ``now``, in the caller's transaction; a word for the job's summary."""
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
    """One pass of ``hub.channel_digests`` at ``now`` (the database's now when None), each channel in a transaction
    of its own; how many channels ended in each outcome."""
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
        except Exception:  # one channel failing leaves the others their digest
            log.exception("a channel digest failed", extra={"login": row.login, "channel": row.kind})
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))
