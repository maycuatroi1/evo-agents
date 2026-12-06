"""The members' channels of core plugins: linking and unlinking a channel; the one-time codes a channel is linked with
(channel_link_codes, schema 0063); what a member may answer from a channel; and what a channel's class reads of a
notification. ``notifications.repository.channels`` holds their SQL (the member a channel of a kind speaks for, found
by its config, and the state a channel keeps among it). The API of core plugins
(``evo_agents.hub.server.core_plugin_api``) builds on both, and ``docs/plugins.md`` (The core plugin API) is the
design.

A channel is a row of notification_channels: one member, one kind, the config its plugin stores (a chat's ids, say),
and the web session that linked it (``token_id``). It speaks for its member only while that session lives: the same
member's web session, neither revoked nor expired (``live_session``). Linking takes a live session and replaces the
member's channel of that kind; ``unique_on`` names the config keys that identify a chat, so a chat speaks for one
member and another member's link to it goes. Unlinking deletes the channel, whose deliveries go with it.

A hub admin may link a member's channel instead (``admin_link``), for a member who does not reach the hub's web: the
row keeps no session and names the admin (``linked_by``, schema 0268), and it speaks for its member until it is
unlinked or linked again (``channel_live``). The member's own link from the web takes its place.

These rules came from the Telegram channel (the core plugin telegram, ``evo_core_plugins.telegram`` of
evo-agents-core-plugins), which reaches them through the API like any other core plugin.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import telegram
from evo_agents.hub.redact import redact
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.notifications.models import (
    ANSWERABLE,
    BY_DEFAULT_LABEL,
    BY_LABEL,
    BY_PROJECT,
    LABELLED_ANSWER,
    MAX_CONFIG_BYTES,
    NO_USER,
    NOT_YOURS,
    RESTRICTED_ANSWER,
    SESSION_ENDED,
    Found,
    Outgoing,
)
from evo_agents.hub.server.notifications.repository import channels
from evo_agents.hub.server.notifications.service import channel_digests
from evo_agents.hub.server.notifications.service.channels import SENDING
from evo_agents.hub.server.outputs.service import notices as output_notices


def json_object(value, what: str, limit: int = MAX_CONFIG_BYTES) -> dict:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{what} is a JSON object with string keys")
    try:
        text = json.dumps(dict(value), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} is not JSON: {exc}") from None
    if len(text.encode()) > limit:
        raise ValueError(f"{what} is at most {limit // 1024} KiB of JSON")
    return json.loads(text)


async def user_named(conn: AsyncConnection, login: str):
    found = await channels.user_named(conn, login)
    if found is None:
        raise HTTPException(404, NO_USER.format(login=login))
    return found


async def link(
    conn: AsyncConnection,
    *,
    user_id: int,
    login: str,
    token_id: int,
    kind: str,
    config: dict,
    unique_on: tuple[str, ...] = (),
) -> Found:
    if not await channels.session_live(conn, user_id, token_id):
        raise HTTPException(403, SESSION_ENDED)
    bound = {"config": config, "enabled": True, "token_id": token_id, "linked_by": None}
    channel_id = await channels.bind(conn, user_id, kind, bound, unique_on)
    await audit.record(conn, actor_id=user_id, token_id=token_id, action=f"{kind}.link", target=f"{kind} user:{login}")
    return Found(user_id, login, channel_id, dict(config))


async def admin_link(
    conn: AsyncConnection,
    *,
    login: str,
    kind: str,
    config: dict,
    unique_on: tuple[str, ...] = (),
    actor_id: int,
    actor_token_id: int | None,
) -> Found:
    found = await user_named(conn, login)
    bound = {"config": config, "enabled": True, "token_id": None, "linked_by": actor_id}
    channel_id = await channels.bind(conn, found.id, kind, bound, unique_on)
    await audit.record(
        conn,
        actor_id=actor_id,
        token_id=actor_token_id,
        action=f"{kind}.link",
        target=f"{kind} user:{found.login} by=admin",
    )
    return Found(found.id, found.login, channel_id, dict(config))


async def unlink(
    conn: AsyncConnection,
    *,
    user_id: int,
    kind: str,
    by: str,
    actor_id: int | None = None,
    actor_token_id: int | None = None,
) -> bool:
    login = await channels.delete_channel(conn, user_id, kind)
    if login is not None:
        await audit.record(
            conn,
            actor_id=user_id if actor_id is None else actor_id,
            token_id=actor_token_id,
            action=f"{kind}.unlink",
            target=f"{kind} user:{login} by={by}",
        )
    return login is not None


async def new_link_code(conn: AsyncConnection, *, user_id: int, token_id: int, kind: str) -> tuple[str, datetime]:
    if not await channels.session_live(conn, user_id, token_id):
        raise HTTPException(403, SESSION_ENDED)
    code = telegram.new_code()
    expires_at = await channels.new_link_code(
        conn,
        user_id=user_id,
        token_id=token_id,
        kind=kind,
        code_hash=telegram.code_hash(code),
        seconds=telegram.LINK_SECONDS,
    )
    return code, expires_at


async def redeem_link_code(conn: AsyncConnection, kind: str, code: str):
    if not isinstance(code, str) or not telegram.LINK_CODE.fullmatch(code):
        return None
    return await channels.redeem_link_code(conn, kind, telegram.code_hash(code))


def kept_from(row, level: str, location: str | None, below: bool = False) -> bool:
    if row is None:
        return True
    return telegram.restricted_for(row.clearance, row.levels, row.locations, level, location, below=below)


def effective_label(label: str | None, default_label, levels) -> str | None:
    if label is not None:
        return label
    if isinstance(default_label, Mapping) and isinstance(default_label.get("level"), str):
        return default_label["level"]
    levels = list(levels or [])
    return levels[-1] if levels else None


def labelled_kept(row, level: str, below: bool = False) -> bool:
    return telegram.label_kept_from(row.label, row.levels, row.channel_clearance, level, below=below)


async def answerable_project(
    conn: AsyncConnection,
    user_id: int,
    kind: str,
    item_id: int,
    level: str,
    location: str | None,
    below: bool = False,
    *,
    channel: str | None = None,
) -> str:
    row = await channels.answer_rules(conn, user_id, kind, item_id, channel)
    if row is None:
        raise HTTPException(404, NOT_YOURS)
    if row.label is not None:
        if labelled_kept(row, level, below):
            raise HTTPException(403, LABELLED_ANSWER.format(label=row.label, decision_id=item_id))
    elif kept_from(row, level, location, below):
        raise HTTPException(403, RESTRICTED_ANSWER)
    return row.name


def _redacted(value):
    return redact(value) if isinstance(value, str) else value


def _channel_decision(row) -> dict:
    found = dict(row._mapping)
    options = []
    for option in found.pop("options") or []:
        shown = {**option, "label": _redacted(option.get("label"))}
        if option.get("description") is not None:
            shown["description"] = _redacted(option["description"])
        options.append(shown)
    chosen = next((item for item in options if item.get("key") == found.get("answer_option")), None)
    texts = ("question", "context", "run_title", "recommended_reason", "undo")
    return {
        **found,
        **{key: _redacted(found[key]) for key in texts},
        "options": options,
        "evidence": [_redacted(ref) for ref in found["evidence"] or []],
        "answer_label": None if chosen is None else chosen["label"],
    }


async def _restriction(
    conn: AsyncConnection, notification: Outgoing, told: dict, level: str, location: str | None, below: bool
) -> tuple[bool, str]:
    sending = SENDING.get()
    restricted = notification.kind in ANSWERABLE
    by = BY_PROJECT
    rules = None
    if notification.kind == "decision" and notification.decision_id is not None:
        channel = None if sending is None else sending.channel
        rules = await channels.decision_rules(conn, notification.decision_id, channel)
        if "edit" in told and rules is not None:
            told["edit"]["state"] = rules.state
    if rules is not None:
        told["label"] = effective_label(rules.label, rules.default_label, rules.levels)
        told["label_given"] = rules.label is not None
        if rules.label is not None:
            restricted, by = labelled_kept(rules, level, below), BY_LABEL
        else:
            restricted, by = kept_from(rules, level, location, below), BY_DEFAULT_LABEL
    elif notification.project is not None:
        restricted = kept_from(await channels.rules_of(conn, notification.project), level, location, below)
    return restricted, by


async def prepare(
    conn: AsyncConnection, notification: Outgoing, level: str, location: str | None, below: bool = False
) -> Outgoing:
    sending = SENDING.get()
    told: dict = {}
    if sending is not None and sending.edit_of is not None:
        told["edit"] = {"delivery_id": sending.edit_of, "external_id": sending.edit_external_id, "state": None}
    restricted, by = await _restriction(conn, notification, told, level, location, below)
    if notification.notice_kind == runs.CHANNEL_DIGEST_NOTICE:  # of no project: each project's lines by its own rule
        kept = set()
        for project in channel_digests.projects_of(notification.details):
            if kept_from(await channels.rules_of(conn, project), level, location, below):
                kept.add(project)
        notification = dataclasses.replace(notification, body=channel_digests.text(notification.details, kept))
    if notification.kind == "decision":  # the title and the body repeat the question
        notification = dataclasses.replace(
            notification, title=redact(notification.title), body=_redacted(notification.body)
        )
    if restricted:
        return dataclasses.replace(notification, extra={"restricted": True, "restricted_by": by, **told})
    extra: dict = {"restricted": False, **told}
    if notification.decision_id is not None:
        row = await channels.channel_decision(conn, notification.decision_id)
        labelled = {"label": told.get("label"), "label_given": told.get("label_given", False)}
        extra["decision"] = None if row is None else {**_channel_decision(row), **labelled}
    if notification.proposal_id is not None:
        extra["proposal"] = await channels.channel_proposal(conn, notification.proposal_id)
    carried = await output_notices.channel_outputs(conn, notification)
    if carried is not None and carried[1]:
        extra["outputs"], extra["outputs_count"] = carried
    return dataclasses.replace(notification, extra=extra)
