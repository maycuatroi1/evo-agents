"""The tiers of chat channels: which of a member's chat channels get a notification, at once or in the channel's
digest. ``docs/notifications.md`` (Channel tiers) is the design.

A chat channel is a row of notification_channels whose kind the hub sends (``chat_kinds``): a kind of CHANNELS but the
web and the push devices, or one a core plugin contributes to the channels. Each kind of notification (decision,
proposal, a kind of notice of the hub's, a kind a core plugin's manifest contributes to ``notice_kinds``) is of one
tier on each of them for a member: ``now``, a delivery due at once; ``digest``, a delivery kept for the channel's digest
(state ``digest``, which the job of deliveries never takes); ``off``, no delivery there. The Inbox gets every
notification whatever its tiers, and push keeps its own tiers (``evo_agents.hub.server.push.service.tiers``).

The tier of one notification on one channel is, in this order: the member's choice for the kind on the channel's kind
(notification_preferences.channel_tiers); the default the admins of the notification's project chose
(project_notification_defaults); the hub's (``hub_default``): now for a decision asked of the member, a release that
went wrong, a notice whose details ask something and the kinds of DEFAULT_NOW; off for DEFAULT_OFF; for a core plugin's
kind its manifest's ``default_tier``, digest when it names none; digest for every other.

Before the tiers, ``routing`` keeps a notification off every chat channel of the member when its project is one they
turned off (``channel_off_projects``), when its kind is one of NOT_ON_CHANNELS, and, with its devices too, when its
details say the member gets it only as a watcher (``details.audience`` WATCHER) and they watch only their own work
(``watch`` mine, the default). A notice that names the piece of work it belongs to (``details.group``) is due on its
channels COALESCE_WINDOW after it is stored, while the member gathers notices (``coalesce_notices``, the default), so
those of the same group that come meanwhile go out with it as one message (``service.coalesce``).

GET and PUT /v1/projects/{project}/notification-defaults read and set a project's defaults: any member reads them, an
admin of the project sets them, audited ``notification.settings`` as a member's settings are. A member's own choices
are set with their notification settings (``evo_agents.hub.server.outputs.service.notices``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import core_registry
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.errors import Forbidden, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.notifications.models import (
    COALESCE_WINDOW,
    DEFAULT_NOW,
    DEFAULT_OFF,
    MAX_GROUP_CHARS,
    NOT_ON_CHANNELS,
    WEB,
    ChannelTier,
    ChannelTierChoice,
    ProjectNotificationDefaults,
    ProjectNotificationDefaultsIn,
)
from evo_agents.hub.server.notifications.repository import tiers as repository
from evo_agents.hub.server.notifications.service.channels import CHANNELS
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.push import repository as push_repository
from evo_agents.hub.server.push.models import RELEASED
from evo_agents.hub.server.push.service import tiers as push_tiers
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables.areas.push import ALL, CHANNEL_TIERS, DIGEST, MINE, NOW, OFF, WATCHES
from evo_agents.hub.tables.areas.push import KINDS as DEVICE_KINDS

log = logging.getLogger(__name__)

PENDING = "pending"  # the state of a delivery due at once


# The kinds


def plugin_kinds() -> dict[str, str]:
    """Each kind of notice the core plugins of this process contribute (``notice_kinds``), with its ``default_tier``:
    DIGEST when its manifest names none."""
    found = {}
    for _, item in core_registry().contributions("notice_kinds"):
        tier = item.get("default_tier")
        found[item["name"]] = tier if tier in CHANNEL_TIERS else DIGEST
    return found


def notification_kinds() -> list[str]:
    """The kinds of notification a chat channel's tiers hold: decision, proposal, the hub's notices but those of
    NOT_ON_CHANNELS, then the core plugins'."""
    hub = [kind for kind in ("decision", "proposal", *runs.NOTICE_KINDS) if kind not in NOT_ON_CHANNELS]
    return list(dict.fromkeys([*hub, *plugin_kinds()]))


def chat_kinds() -> list[str]:
    """The kinds of chat channel the hub sends: those CHANNELS names but the web and the push devices, then those the
    core plugins contribute to the channels."""
    own = [kind for kind in CHANNELS if kind != WEB and kind not in DEVICE_KINDS]
    contributed = [item["name"] for _, item in core_registry().contributions("channels")]
    return list(dict.fromkeys([*own, *contributed]))


def hub_default(kind: str, *, asked_of_member: bool = False, event: str | None = None, asks: bool = False) -> str:
    """The hub's tier of one notification of ``kind`` (a notice's kind for a notice) on a chat channel (the module)."""
    if kind == "decision":
        return NOW if asked_of_member else DIGEST
    if kind == "release":
        return DIGEST if event == RELEASED else NOW
    if asks or kind in DEFAULT_NOW:
        return NOW
    if kind in DEFAULT_OFF:
        return OFF
    return plugin_kinds().get(kind, DIGEST)


def kind_default(kind: str) -> str:
    """The hub's tier of ``kind`` as the settings show it: now for a decision and a release, of which some
    notifications are now, else ``hub_default``'s."""
    return NOW if kind in ("decision", "release") else hub_default(kind)


def chosen(found) -> dict[str, dict[str, str]]:
    """The tiers a JSON object of channel_tiers holds, each a kind of chat channel to a kind of notification to one of
    CHANNEL_TIERS."""
    if not isinstance(found, dict):
        return {}
    return {
        channel: {kind: tier for kind, tier in kinds.items() if tier in CHANNEL_TIERS}
        for channel, kinds in found.items()
        if isinstance(kinds, dict)
    }


def merged(tiers: dict[str, dict[str, str]], choices: list[ChannelTierChoice]) -> dict[str, dict[str, str]]:
    """``tiers`` with ``choices`` set: a tier of None takes the kind back to the default, and a channel left without
    any goes."""
    found = {channel: dict(kinds) for channel, kinds in tiers.items()}
    for choice in choices:
        kinds = found.setdefault(choice.channel, {})
        if choice.tier is None:
            kinds.pop(choice.kind, None)
        else:
            kinds[choice.kind] = choice.tier
    return {channel: kinds for channel, kinds in found.items() if kinds}


def refused(choices: list[ChannelTierChoice]) -> str | None:
    """Why ``choices`` name a kind of channel or of notification the hub does not have, or None."""
    channels, kinds = set(chat_kinds()), set(notification_kinds())
    wrong_channels = sorted({choice.channel for choice in choices} - channels)
    if wrong_channels:
        return (
            f"{', '.join(wrong_channels)}: not a kind of chat channel this hub sends; it sends "
            f"{', '.join(sorted(channels)) or 'none'}"
        )
    wrong_kinds = sorted({choice.kind for choice in choices} - kinds)
    if wrong_kinds:
        return f"{', '.join(wrong_kinds)}: not a kind of notification a chat channel gets"
    return None


def shown(channels: list[str], tiers: dict[str, dict[str, str]]) -> list[ChannelTier]:
    """Each kind of notification on each of ``channels``, with the tier ``tiers`` chose or the hub's."""
    found = []
    for channel in channels:
        own = tiers.get(channel, {})
        for kind in notification_kinds():
            suggested = kind_default(kind)
            tier = own.get(kind, suggested)
            found.append(ChannelTier(channel=channel, kind=kind, tier=tier, chosen=kind in own, suggested=suggested))
    return found


def described(choices: list[ChannelTierChoice]) -> str:
    """What an audit row says of ``choices``."""
    return " ".join(f"channel:{c.channel}:{c.kind}={c.tier or 'default'}" for c in choices)


# One notification


@dataclass(frozen=True)
class Routing:
    """Where one notification goes besides the web: each chat channel's delivery (its id and the state it starts in,
    pending or digest), whether its member's devices may get it by the push tiers, and how long its pending deliveries
    on chat channels wait for the notices of its group (None: due at once)."""

    channels: tuple[tuple[int, str], ...]
    push: bool
    wait: timedelta | None = None


def _details(details, key: str):
    return details.get(key) if isinstance(details, dict) else None


def group_of(details) -> str | None:
    """The piece of work a notification's details name (``details.group``), by which notices are gathered; None
    without one, or for a value that is not a short string."""
    found = _details(details, runs.NOTICE_GROUP)
    if isinstance(found, str) and found.strip() and len(found) <= MAX_GROUP_CHARS:
        return found
    return None


async def routing(
    conn: AsyncConnection,
    *,
    user_id: int,
    kind: str,
    notice_kind: str | None,
    project_id: int | None,
    decision_id: int | None,
    details: dict | None,
) -> Routing:
    """Where a notification of ``kind`` (and ``notice_kind``) of ``project_id`` to member ``user_id`` goes (the
    module)."""
    key = push_tiers.kind_of(kind, notice_kind)
    row = await push_tiers.preferences(conn, user_id)
    watch = row.watch if row is not None and row.watch in WATCHES else MINE
    if _details(details, runs.NOTICE_AUDIENCE) == runs.WATCHER and watch != ALL:
        return Routing((), push=False)
    off_projects = row.channel_off_projects if row is not None and isinstance(row.channel_off_projects, list) else []
    if key in NOT_ON_CHANNELS or (project_id is not None and project_id in off_projects):
        return Routing((), push=True)
    channels = await repository.channels_of(conn, user_id, enabled_only=True)
    if not channels:
        return Routing((), push=True)
    own = chosen(row.channel_tiers if row is not None else None)
    project = {}
    if project_id is not None:
        found = await repository.project_defaults(conn, project_id)
        project = chosen(found.channel_tiers) if found is not None else {}
    default: str | None = None
    routes = []
    for channel in channels:
        tier = own.get(channel.kind, {}).get(key) or project.get(channel.kind, {}).get(key)
        if tier is None:
            if default is None:
                default = await _hub_default(conn, key, user_id, decision_id, details)
            tier = default
        if tier != OFF:
            routes.append((channel.id, PENDING if tier == NOW else runs.DIGEST_DELIVERY))
    gathers = kind == "notice" and group_of(details) is not None and (row is None or row.coalesce_notices)
    return Routing(tuple(routes), push=True, wait=COALESCE_WINDOW if gathers else None)


async def _hub_default(conn: AsyncConnection, key: str, user_id: int, decision_id: int | None, details) -> str:
    asked = (
        key == "decision" and decision_id is not None and await push_repository.asked_of(conn, decision_id) == user_id
    )
    event = _details(details, "event")
    asks = key != "decision" and _details(details, runs.REPORT_ASK) is not None
    return hub_default(key, asked_of_member=asked, event=event if isinstance(event, str) else None, asks=asks)


# A member's settings


async def member_settings(conn: AsyncConnection, user_id: int, row) -> tuple[list[ChannelTier], list[dict], str]:
    """Member ``user_id``'s channel tiers on each chat channel they linked, each project they hold a grant on with
    whether its notifications reach their chat channels, and their watch, from ``row`` (their preferences or None)."""
    sent = set(chat_kinds())
    linked = [channel.kind for channel in await repository.channels_of(conn, user_id) if channel.kind in sent]
    tiers = shown(linked, chosen(row.channel_tiers if row is not None else None))
    off = set(row.channel_off_projects or []) if row is not None else set()
    projects = [
        {"project": project.name, "on": project.id not in off}
        for project in await repository.granted_projects(conn, user_id)
    ]
    watch = row.watch if row is not None and row.watch in WATCHES else MINE
    return tiers, projects, watch


async def off_projects(conn: AsyncConnection, user_id: int, row, choices: dict[str, bool]) -> list[int]:
    """The ids of the projects member ``user_id``'s chat channels leave out once ``choices`` (a project's name to
    whether it is on) are set on ``row``'s; Unprocessable for a project they hold no grant on."""
    granted = {project.name: project.id for project in await repository.granted_projects(conn, user_id)}
    unknown = sorted(set(choices) - set(granted))
    if unknown:
        raise Unprocessable(f"{', '.join(unknown)}: not a project you hold a grant on")
    off = [value for value in (row.channel_off_projects or []) if isinstance(value, int)] if row is not None else []
    for name, on in choices.items():
        if on:
            off = [value for value in off if value != granted[name]]
        elif granted[name] not in off:
            off.append(granted[name])
    return off


async def recent_counts(conn: AsyncConnection, user_id: int, days: int) -> list[dict]:
    """How many notifications member ``user_id`` got of each kind in the last ``days`` days, most first."""
    return [{"kind": row.kind, "count": row.count} for row in await repository.recent_counts(conn, user_id, days)]


# A project's defaults


def _defaults(project: str, row) -> ProjectNotificationDefaults:
    tiers = shown(chat_kinds(), chosen(row.channel_tiers if row is not None else None))
    return ProjectNotificationDefaults(
        project=project,
        channel_tiers=tiers,
        updated_by=row.updated_by if row is not None else None,
        updated_at=row.updated_at if row is not None else None,
    )


async def show_defaults(request: Request, user: Principal, project: str) -> ProjectNotificationDefaults:
    """The tiers project ``project``'s members get on their chat channels until they choose one, for any member."""
    async with UnitOfWork(request.app.state.engine) as conn:
        access = await project_access(conn, user, project)
        return _defaults(access.name, await repository.project_defaults(conn, access.project_id))


async def set_defaults(
    request: Request, user: Principal, project: str, body: ProjectNotificationDefaultsIn
) -> ProjectNotificationDefaults:
    """Set what ``body`` names of project ``project``'s channel tiers, an admin of it only, audited; the defaults as
    they are then."""
    wrong = refused(body.channel_tiers)
    if wrong is not None:
        raise Unprocessable(wrong)
    async with UnitOfWork(request.app.state.engine) as conn:
        access = await project_access(conn, user, project)
        if not holds(access.role, "admin"):
            raise Forbidden(f"setting the notification defaults of project {access.name} needs the admin role on it")
        before = await repository.project_defaults(conn, access.project_id)
        tiers = merged(chosen(before.channel_tiers if before is not None else None), body.channel_tiers)
        await repository.set_project_defaults(conn, access.project_id, tiers, user.user_id)
        said = described(body.channel_tiers)
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.NOTIFICATION_SETTINGS,
            target=f"{access.name} notifications:defaults {said}",
            project_id=access.project_id,
        )
        found = _defaults(access.name, await repository.project_defaults(conn, access.project_id))
    log.info("notification defaults set", extra={"project": access.name, "login": user.login, "settings": said})
    return found
