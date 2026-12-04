"""What a core plugin writes to the hub's own data (API 1.3): an event of its own on a project's stream, a value of a
project's signal, a join link of a project, a build of a project's knowledge graph, and notices of its own kinds; since
1.11 the operations event ``work.stuck`` of work it keeps that waits on nobody the hub knows of. Each write takes the
caller's connection and happens in its transaction. Private to ``core_plugin_api``."""

from __future__ import annotations

import secrets
from collections.abc import Iterable, Mapping
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import hub_events, signals
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.build.queue import queue_if_configured
from evo_agents.hub.plugin.calls import enabled_in, manifest_of
from evo_agents.hub.server import audit as audit_log
from evo_agents.hub.server.core_plugin_api.models.types import Invite, Plugin, Refused, SignalPushed
from evo_agents.hub.server.core_plugin_api.repository.writes import (
    add_ingest_key,
    add_join_invite,
    first_admin,
    granted_users,
    ingest_keys,
)
from evo_agents.hub.server.core_plugin_api.service.access import ROLES
from evo_agents.hub.server.core_plugin_api.service.handles import own_plugin, refusing
from evo_agents.hub.server.core_plugin_api.service.reads import enabled_project
from evo_agents.hub.server.hub_admin.service.admin import project_ladder
from evo_agents.hub.server.identity.models.invites import DEFAULT_DAYS, JOIN, PAGE, PREFIX, TOKEN_BYTES
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.server.security import hash_token
from evo_agents.hub.server.signals.models import SignalIn

SIGNAL_DAYS = 90  # how long a value pushed stays, as the plugins of evo-agents keep theirs
MAX_INVITE_DAYS = 30
MAX_NOTICE_USERS = 500
NO_ADMIN = "project {project} has no admin to own the ingest key {key}, so the plugin pushes no signal there"
KEY_REVOKED = "an admin of project {project} revoked the ingest key {key} and made no other: the plugin pushes none"
NOT_A_KIND = "{kind!r} is not a notice kind plugin {plugin} contributes ({kinds})"


# Events


async def emit_event(conn: AsyncConnection, plugin: Plugin, project: str, name: str, payload: dict) -> int:
    """Record the plugin's event ``name`` (kind ``plugin.<its id, - as _>.<name>``) on ``project``'s stream, which
    loop rules read, and queue a tick of its Loop when that is on; the event's id."""
    project_id = await enabled_project(conn, plugin, project)
    if not isinstance(payload, dict):
        raise ValueError("an event's payload is a dict")
    return await hub_events.record(conn, hub_events.own_kind(plugin.id, name), project_id, payload)


async def report_stuck(
    conn: AsyncConnection,
    plugin: Plugin,
    project: str,
    *,
    ref: str,
    state: str,
    since: datetime,
    link: str | None = None,
) -> int:
    """(1.11) Tell the ops of ``project`` that work the plugin keeps, which it names ``ref``, has been in ``state``
    since ``since`` while no run of it failed and no decision of it is open, so nothing else of the hub tells of it: the
    operations event ``work.stuck``. With ops on in the project's default system it becomes an item of the batch of the
    plugin and ``state``, which the system's Orchestrator reads in a thread of its ops chat; with ops off nothing reads
    it. ``ref`` is the plugin's ids (letters, digits and ``_.:/#-``, at most 200), ``state`` a code (lowercase,
    digits and ``_``, at most 41), never a text: the words stay with the plugin, at ``link``, a path of the hub's web.
    The hub folds nothing: report each state once. The event's id."""
    own_plugin(plugin)
    project_id = await enabled_project(conn, plugin, project)
    if not isinstance(ref, str) or not ops_events.WORK_REF.fullmatch(ref):
        raise ValueError("a stuck work's ref is the plugin's ids: letters, digits and _.:/#-, at most 200")
    if not isinstance(state, str) or not ops_events.WORK_STATE.fullmatch(state):
        raise ValueError("a stuck work's state is a code: a lowercase letter, then lowercase letters, digits and _")
    if not isinstance(since, datetime) or since.tzinfo is None:
        raise ValueError("since is a datetime with a timezone")
    if link is not None and not (isinstance(link, str) and link.startswith("/") and not link.startswith("//")):
        raise ValueError("a stuck work's link is a path of the hub's web, such as /p/<project>/x/<plugin>")
    return await ops_events.work_stuck(
        conn, project_id=project_id, plugin_id=plugin.id, ref=ref, state=state, since=since, link=link
    )


# Signals


async def plugin_pusher(conn: AsyncConnection, plugin: Plugin, project: str, project_id: int) -> signals.Pusher:
    """The pusher of the ingest key named after the plugin, made on first use with a token nobody reads, owned by the
    project's first admin."""
    rules = await signals.project_rules(conn, project_id)
    found = await ingest_keys(conn, project_id, plugin.id)
    live = next((row for row in found if row.revoked_at is None), None)
    if live is None and found:
        raise Refused(409, KEY_REVOKED.format(project=project, key=plugin.id))
    if live is None:
        owner = await first_admin(conn, project_id)
        if owner is None:
            raise Refused(409, NO_ADMIN.format(project=project, key=plugin.id))
        token = signals.new_ingest_token()  # nobody reads it: the plugin writes in this process
        level = rules.default_label.get("level")
        live = await add_ingest_key(conn, project_id, plugin.id, level, signals.hash_token(token), owner)
    return signals.Pusher(project_id, rules, "ingest", live.id, plugin.id, live.max_level)


async def push_signal(
    conn: AsyncConnection,
    plugin: Plugin,
    project: str,
    key: str,
    value: float | None = None,
    *,
    text: str | None = None,
    measured_at: datetime | None = None,
    tenant: str | None = None,
    external_id: str | None = None,
    days: int = SIGNAL_DAYS,
) -> SignalPushed:
    """Push one value of signal ``key`` (a key an admin of ``project`` declared) as the project's ingest key named
    after the plugin, which it makes on first use; sent again with the same ``external_id`` it is stored once. 409 when
    the project has no admin to own the key, or one revoked it."""
    project_id = await enabled_project(conn, plugin, project)
    with refusing():
        item = SignalIn(
            key=key, value=value, text=text, source=plugin.id, measured_at=measured_at, tenant=tenant,
            external_id=external_id,
        )  # fmt: skip
    pusher = await plugin_pusher(conn, plugin, project, project_id)
    with refusing():
        try:
            done = await signals.push(conn, pusher, [item], days)
        except signals.SignalError as exc:
            raise Refused(exc.status, exc.message) from None
    refused = done.rejected[0]["reason"] if done.rejected else None
    return SignalPushed(done.accepted == 1, done.duplicates == 1, refused)


# Invites


def _url(config: HubConfig | None, token: str) -> str | None:
    return f"{config.public_url}{PAGE}{token}" if config is not None and config.public_url else None


async def create_invite(
    conn: AsyncConnection,
    plugin: Plugin,
    config: HubConfig | None,
    project: str,
    *,
    created_by: int,
    for_login: str | None = None,
    role: str = "reader",
    days: int = DEFAULT_DAYS,
) -> Invite:
    """A join link of ``project`` with ``role`` at the lowest level of its ladder, made by member ``created_by`` (who
    the plugin checked may: an admin of the project, as the hub's route asks), for GitHub login ``for_login`` alone
    when given, valid ``days``; the hub's audit log records it as the member's. The token is in the answer once."""
    project_id = await enabled_project(conn, plugin, project)
    if role not in ROLES:
        raise ValueError(f"a role is one of {', '.join(ROLES)}")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_INVITE_DAYS:
        raise ValueError(f"an invite is valid from 1 to {MAX_INVITE_DAYS} days")
    with refusing():
        _, ladder = await project_ladder(conn, project)
    token = PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
    made = await add_join_invite(
        conn,
        kind=JOIN,
        project_id=project_id,
        role=role,
        max_level=ladder[0],
        for_login=for_login,
        token_hash=hash_token(token),
        created_by=created_by,
        days=days,
    )
    target = f"invite:{made.id} kind={JOIN} project={project} role={role} max_level={ladder[0]}"
    if for_login:
        target += f" for={for_login}"
    await audit_log.record(
        conn, actor_id=created_by, token_id=None, action=audit_log.INVITE_CREATE, target=target, project_id=project_id
    )
    return Invite(made.id, token, _url(config, token), made.expires_at)


# The knowledge graph


async def queue_kg_build(conn: AsyncConnection, plugin: Plugin, project: str) -> None:
    """Queue a build of ``project``'s knowledge graph in the caller's transaction, joining one that waits, when the
    project has a knowledge config: what a plugin calls once the data its kg source gives changed."""
    project_id = await enabled_project(conn, plugin, project)
    await queue_if_configured(JobQueue.in_transaction(), conn, project_id, project)


# Notices


async def notify(
    conn: AsyncConnection,
    plugin: Plugin,
    project: str,
    notice_kind: str,
    *,
    users: Iterable[int],
    title: str,
    body: str | None = None,
    link: str | None = None,
    details: Mapping | None = None,
) -> tuple[int, ...]:
    """A notice of ``notice_kind``, a kind the plugin's manifest contributes (``notice_kinds``), of ``project`` for
    each member of ``users`` who holds a grant on it, on each of their channels that is on; the ids of the notices, in
    the order of ``users``. Members without a grant are left out. ``details`` (a mapping that JSON holds) is kept
    with the notice as the Inbox gives it."""
    own_plugin(plugin)
    project_id = await enabled_project(conn, plugin, project)
    enabled = await enabled_in(conn, plugin.id, project_id)
    kinds = [item["name"] for item in manifest_of(enabled).contributions("notice_kinds")]
    if notice_kind not in kinds:
        raise ValueError(NOT_A_KIND.format(kind=notice_kind, plugin=plugin.id, kinds=", ".join(kinds) or "none"))
    wanted = list(dict.fromkeys(users))
    if len(wanted) > MAX_NOTICE_USERS:
        raise ValueError(f"a notice goes to at most {MAX_NOTICE_USERS} members at once")
    if link is not None and not (isinstance(link, str) and link.startswith("/") and not link.startswith("//")):
        raise ValueError("a notice's link is a path of the hub's web, such as /p/<project>/runs")
    if details is not None and not isinstance(details, Mapping):
        raise ValueError("a notice's details are a mapping")
    held = await granted_users(conn, project_id, wanted)
    found = []
    for user_id in wanted:
        if user_id in held:
            found.append(
                await NOTIFIER.notify(
                    conn,
                    user_id=user_id,
                    kind="notice",
                    notice_kind=notice_kind,
                    title=title,
                    body=body,
                    project_id=project_id,
                    details=None if details is None else dict(details),
                    link=link,
                )
            )
    return tuple(found)
