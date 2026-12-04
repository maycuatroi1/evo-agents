"""The notice of the files a run's agent made for its owner (``runs.OUTPUT_NOTICE``, plan run-outputs), what of a
notification's files a channel may send, and the notices a member turned off. ``docs/notifications.md`` (Notices,
What never goes to Telegram) is the design.

``outputs_recorded`` runs in the transaction that records outputs (``store.record``), holding the run's row.
The files of sources sent and outputs it took (an image taken out of a tool's result never) become one notice of kind
``run_outputs`` to the run's owner, gathered a minute a run: the first files store the notification with its
deliveries due OUTPUT_NOTICE_SECONDS later, and the files that come before any channel tried it join it (its details,
title and body). The notice only reports (``runs.REPORT_NOTICE_KINDS``): it is stored read and goes to the web
alone, so the gathering holds its web delivery and no channel or device ever gets it. Once the web took it, or is
taking it now (its delivery locked), the next files start a new notice, due a minute after they came. A chat
run sends none: its files go under its messages in the thread. A file a question carries goes with the question:
``withdraw`` takes it out of the run's notice no channel tried yet, and drops a notice left with none. A member who
turned the kind off (``muted``) gets no such notice; their decisions and every other notice still come.

``channel_outputs`` is what a channel cleared for a notification's project may send of its files (``member_channels
.prepare``): those of a decision, or of a notice of a run's files, never of source tool, at most CHANNEL_OUTPUTS of
them, each with a presigned GET of its bytes when the job's pass has the blob store (``notifications.service.channels.PASS_BLOBS``).

GET and PUT /v1/me/notification-settings read and set the notices the caller turned off, whether their push
notifications hide details (``hide_details``: only the kind of thing, the project and the link, ``push_payload``), the
tier of each kind of notification for push (interrupt, brief or off, and whether the caller chose it or it is the
hub's default; a core plugin's kinds included), their quiet hours, their time zone (an IANA name Postgres knows, as
the Curator's charter is checked; the hub's EVO_HUB_WEB_TIME_ZONE until they choose one) and the local time of their
summary push (``push_tiers``); and what reaches their chat channels (``channel_tiers``): the tier of each kind on each
chat channel they linked (now, digest or off), the projects whose notifications their chat channels leave out, and
whether a notification sent to them only as a watcher goes out (``watch``); when their chat channels get their digests
(``digest_times``, ``digest_skip_weekend``), whether notices of one piece of work are gathered into one message
(``coalesce``) and the channels their quiet hours hold (``quiet_channels``: push for their devices, or a kind of chat
channel), as ``notifications.service.channel_digests`` reads them. GET adds how many notifications of each kind they got
in the last RECENT_DAYS days (``recent_counts``), from which the web works out what a choice changes. Audited
``notification.settings``, naming the kinds and the choices. A PUT sets what it names and leaves the rest: a tier, the
quiet hours, the time zone, the time of the summary push, the digest times or the quiet channels set to null goes back
to the default (no quiet hours; the hub's digest times; every channel quiet); a kind of notification or of chat channel
the hub does not have, or a project the caller holds no grant on, is 422 and changes nothing.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import outputs
from evo_agents.hub.config.core import DEFAULT_WEB_TIME_ZONE
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.errors import Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.notifications.models import RECENT_DAYS, Outgoing
from evo_agents.hub.server.notifications.service import channel_tiers
from evo_agents.hub.server.notifications.service.channels import PASS_BLOBS
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.outputs.models.notices import (
    ChannelProject,
    NoticeKindCount,
    NoticeSetting,
    NotificationSettings,
    NotificationSettingsIn,
    QuietHours,
    TierSetting,
)
from evo_agents.hub.server.outputs.repository import notices as repository
from evo_agents.hub.server.push.service import tiers as push_tiers
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables.areas.push import DEFAULT_DIGEST_AT, DEFAULT_DIGEST_TIMES, PUSH

log = logging.getLogger(__name__)

GATHER = timedelta(seconds=runs.OUTPUT_NOTICE_SECONDS)
NAMES_IN_BODY = 20  # files a notice's body names; the rest it counts
CAPTION_CHARS = 200  # of a file's caption in a notice's body
CHANNEL_OUTPUTS = 10  # files a channel gets of one notification: a media group of Telegram holds 10


# The notices a member turned off


async def muted(conn: AsyncConnection, user_id: int, notice_kind: str) -> bool:
    """Whether member ``user_id`` turned the notices of ``notice_kind`` off."""
    return await repository.muted(conn, user_id, notice_kind)


async def _settings(conn: AsyncConnection, user_id: int, hub_zone: str) -> NotificationSettings:
    off = await repository.muted_kinds(conn, user_id)
    row = await push_tiers.preferences(conn, user_id)
    chosen = push_tiers.chosen_tiers(row)
    tiers = [
        TierSetting(kind=kind, tier=chosen.get(kind, push_tiers.kind_default(kind)), chosen=kind in chosen)
        for kind in push_tiers.all_kinds()
    ]
    on_channels, projects, watch = await channel_tiers.member_settings(conn, user_id, row)
    counts = await channel_tiers.recent_counts(conn, user_id, RECENT_DAYS)
    quiet = None
    if row is not None and row.quiet_start is not None and row.quiet_end is not None:
        quiet = QuietHours(start=row.quiet_start, end=row.quiet_end)
    zone = row.time_zone if row is not None else None
    times = row.digest_times if row is not None and isinstance(row.digest_times, list) else None
    quiet_channels = push_tiers.quiet_channels(row)
    return NotificationSettings(
        notices=[NoticeSetting(kind=k, on=k not in off) for k in runs.MUTABLE_NOTICE_KINDS],
        hide_details=bool(row is not None and row.hide_details),
        tiers=tiers,
        quiet_hours=quiet,
        time_zone=zone or hub_zone,
        time_zone_chosen=zone is not None,
        digest_at=(row.digest_at if row is not None else None) or DEFAULT_DIGEST_AT,
        channel_tiers=on_channels,
        channel_projects=[ChannelProject(**project) for project in projects],
        watch=watch,
        recent_counts=[NoticeKindCount(**count) for count in counts],
        digest_times=sorted(times) if times else list(DEFAULT_DIGEST_TIMES),
        digest_times_chosen=bool(times),
        digest_skip_weekend=row is None or bool(row.digest_skip_weekend),
        coalesce=row is None or bool(row.coalesce_notices),
        quiet_channels=[PUSH, *channel_tiers.chat_kinds()] if quiet_channels is None else quiet_channels,
        quiet_channels_chosen=quiet_channels is not None,
    )


def _hub_zone(request: Request) -> str:
    return getattr(request.app.state.config, "web_time_zone", None) or DEFAULT_WEB_TIME_ZONE


async def settings(request: Request, user: Principal) -> NotificationSettings:
    """The notification settings of the caller (see the module)."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return await _settings(conn, user.user_id, _hub_zone(request))


async def set_settings(request: Request, user: Principal, body: NotificationSettingsIn) -> NotificationSettings:
    """Set what ``body`` names of the caller's notification settings, audited; the settings as they are then."""
    off = [setting.kind for setting in body.notices if not setting.on]
    on = [setting.kind for setting in body.notices if setting.on]
    unknown = sorted({choice.kind for choice in body.tiers} - set(push_tiers.all_kinds()))
    if unknown:
        raise Unprocessable(f"{', '.join(unknown)}: not a kind of notification of this hub")
    wrong = channel_tiers.refused(body.channel_tiers)
    if wrong is not None:
        raise Unprocessable(wrong)
    quiet = sorted(set(body.quiet_channels or []) - {PUSH, *channel_tiers.chat_kinds()})
    if quiet:
        raise Unprocessable(
            f"{', '.join(quiet)}: not a channel quiet hours hold; name {PUSH} or a kind of chat channel this hub sends"
        )
    async with UnitOfWork(request.app.state.engine) as conn:
        if body.time_zone is not None and not await push_tiers.time_zone_known(conn, body.time_zone):
            raise Unprocessable(
                f"{body.time_zone!r} is not a time zone the hub knows: give an IANA name such as Asia/Tokyo"
            )
        values = body.preferences()
        if body.channel_tiers or body.channel_projects:
            row = await push_tiers.preferences(conn, user.user_id)
            if body.channel_tiers:
                tiers = channel_tiers.chosen(row.channel_tiers if row is not None else None)
                values["channel_tiers"] = channel_tiers.merged(tiers, body.channel_tiers)
            if body.channel_projects:
                choices = {choice.project: choice.on for choice in body.channel_projects}
                values["channel_off_projects"] = await channel_tiers.off_projects(conn, user.user_id, row, choices)
        if on:
            await repository.unmute(conn, user.user_id, on)
        if off:
            await repository.mute(conn, user.user_id, off)
        await push_tiers.set_preferences(conn, user.user_id, values)
        shown = body.shown()
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.NOTIFICATION_SETTINGS,
            target=f"notifications:settings {shown}",
        )
        found = await _settings(conn, user.user_id, _hub_zone(request))
    log.info("notification settings set", extra={"login": user.login, "settings": shown})
    return found


# The notice of a run's files


def _size(size: int) -> str:
    for unit, scale in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def _who(kind: str, run_id: int) -> str:
    return f"Run #{run_id}" if kind == "plan" else f"{kind.capitalize()} run #{run_id}"


def _text(kind: str, run_id: int, project: str, files: list) -> tuple[str, str]:
    """(the title, the body) of a notice of ``files`` (rows of id, name, size, caption) of a run."""
    title = f"{_who(kind, run_id)} sent " + (files[0].name if len(files) == 1 else f"{len(files)} files")
    lines = []
    for row in files[:NAMES_IN_BODY]:
        line = f"- {NOTIFIER.one_line(row.name)} ({_size(row.size)})"
        if row.caption:
            line += f": {NOTIFIER.one_line(row.caption, CAPTION_CHARS)}"
        lines.append(line)
    if len(files) > NAMES_IN_BODY:
        lines.append(f"- and {len(files) - NAMES_IN_BODY} more")
    return title, "\n".join([*lines, "", f"Files of {_who(kind, run_id).lower()} in project {project}."])


def _ids(details) -> list[int]:
    found = details.get("outputs") if isinstance(details, dict) else None
    return [value for value in found or [] if isinstance(value, int)]


async def _rewrite(conn: AsyncConnection, notification_id: int, run, files: list) -> None:
    title, body = _text(run.kind, run.id, run.project, files)
    await repository.rewrite(
        conn,
        notification_id,
        NOTIFIER.one_line(title),
        runs.clip(body, runs.MAX_NOTICE_BODY_BYTES),
        {"outputs": [f.id for f in files]},
    )


async def _told(conn: AsyncConnection, run) -> set[int]:
    """The outputs a notice of ``run``'s files to its owner names already: a file sent again with a caption, say, is
    not told twice."""
    return {
        output_id
        for details in await repository.told_details(conn, run.id, run.dispatched_by)
        for output_id in _ids(details)
    }


async def outputs_recorded(conn: AsyncConnection, run_id: int, output_ids: list[int]) -> int | None:
    """Tell the owner of run ``run_id``, whose row the caller holds, of its outputs ``output_ids`` just recorded or
    changed (see the module); the notification's id, or None when nothing is sent."""
    run = await repository.run(conn, run_id)
    if run is None or run.kind == "chat" or await muted(conn, run.dispatched_by, runs.OUTPUT_NOTICE):
        return None
    files = await repository.files(conn, run_id, [i for i in output_ids if i not in await _told(conn, run)])
    if not files:
        return None
    found = await repository.untried_of(conn, run_id, run.dispatched_by)
    if found is not None and await repository.held(conn, found.id):  # else the job's pass is sending it: a new notice
        await _rewrite(conn, found.id, run, await repository.files(conn, run_id, [*_ids(found.details), *output_ids]))
        return found.id
    title, body = _text(run.kind, run_id, run.project, files)
    notification_id = await NOTIFIER.notify(
        conn,
        user_id=run.dispatched_by,
        kind="notice",
        notice_kind=runs.OUTPUT_NOTICE,
        project_id=run.project_id,
        run_id=run_id,
        title=title,
        body=body,
        details={"outputs": [row.id for row in files]},
        link=NOTIFIER.run_link(run.project, run_id),
    )
    await repository.gather(conn, notification_id, GATHER)
    return notification_id


async def withdraw(conn: AsyncConnection, run_id: int, output_ids: list[int]) -> None:
    """Take outputs ``output_ids``, which a question of run ``run_id`` carries now, out of the run's notices of files
    that no channel has tried yet; a notice left with none goes, its deliveries with it."""
    if not output_ids:
        return
    run = await repository.run(conn, run_id)
    if run is None:
        return
    for found in await repository.untried(conn, run_id):
        held = _ids(found.details)
        if not set(held) & set(output_ids) or not await repository.held(conn, found.id):
            continue
        files = await repository.files(conn, run_id, held)
        if files:
            await _rewrite(conn, found.id, run, files)
        else:
            await repository.drop(conn, found.id)


# What a channel may send of a notification's files


async def _channel_files(conn: AsyncConnection, notification: Outgoing) -> list | None:
    """The files of ``notification`` a channel may send, oldest first, or None when it carries none."""
    if notification.kind == "decision" and notification.decision_id is not None:
        return await repository.decision_files(conn, notification.decision_id)
    if notification.notice_kind == runs.OUTPUT_NOTICE and notification.run_id is not None:
        ids = _ids(notification.details)
        return await repository.run_files(conn, notification.run_id, ids) if ids else None
    return None


async def _link(sha256: str, name: str) -> str | None:
    store = PASS_BLOBS.get()
    if store is None:
        return None
    return await asyncio.to_thread(store.presign_get, sha256, filename=outputs.download_name(name))


async def channel_outputs(conn: AsyncConnection, notification: Outgoing) -> tuple[list[dict], int] | None:
    """(the files of ``notification`` a channel may send, at most CHANNEL_OUTPUTS oldest first, and how many there
    are) for a decision or a notice of a run's files, or None for any other notification. A file is its id, name,
    media type, viewer, size, caption and ``url``: a presigned GET of its bytes for GET_TTL, None when the job's pass
    has no blob store. No image taken out of a tool's result is among them."""
    rows = await _channel_files(conn, notification)
    if rows is None:
        return None
    files = [
        {
            "id": row.id,
            "name": row.name,
            "media_type": row.media_type,
            "viewer": outputs.viewer(row.media_type),
            "size": row.size,
            "caption": row.caption,
            "url": await _link(row.sha256, row.name),
        }
        for row in rows[:CHANNEL_OUTPUTS]
    ]
    return files, len(rows)
