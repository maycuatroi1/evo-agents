"""One open Inbox item for each credential of a member that ends, has ended or needs a new sign-in, and for each share
of theirs that ends: told once a credential and mark, settled once the cause is gone."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models import expiry as model
from evo_agents.hub.server.credentials.repository import expiry as repository
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER


def _secret_items(rows: list, now: datetime) -> list[model.Wanted]:
    found = []
    for row in rows:
        mark = model.mark_of(row.expires_at, now, model.SECRET_MARK_DAYS)
        if mark is None or mark.crossed_at <= row.updated_at:
            continue
        details = {
            runs.ITEM_KEY: model.secret_key(row.id, mark, row.expires_at),
            "credential": row.name,
            "secret_id": row.id,
            "mark": mark.name,
            "expires_at": row.expires_at.isoformat(),
        }
        title = model.secret_title(row.name, mark, row.expires_at)
        link = model.MODELS_LINK if row.account else model.SECRETS_LINK
        found.append(model.Wanted(row.owner_id, details[runs.ITEM_KEY], title, link, details))
    return found


def _relogin_items(rows: list) -> list[model.Wanted]:
    found = []
    for row in rows:
        details = {
            runs.ITEM_KEY: model.relogin_key(row.id, row.updated_at),
            "credential": row.name,
            "secret_id": row.id,
            "mark": model.RELOGIN,
        }
        title = model.relogin_title(row.name, row.since)
        found.append(model.Wanted(row.owner_id, details[runs.ITEM_KEY], title, model.MODELS_LINK, details))
    return found


def _share_items(rows: list, now: datetime) -> list[model.Wanted]:
    found = []
    for row in rows:
        mark = model.mark_of(row.expires_at, now, model.SHARE_MARK_DAYS)
        if mark is None:
            continue
        details = {
            runs.ITEM_KEY: model.share_key(row.id, mark, row.expires_at),
            "credential": row.name,
            "secret_id": row.secret_id,
            "share_id": row.id,
            "grantee_kind": row.grantee_kind,
            "grantee": row.grantee,
            "mark": mark.name,
            "expires_at": row.expires_at.isoformat(),
        }
        title = model.share_title(row.name, mark, row.expires_at)
        found.append(model.Wanted(row.owner_id, details[runs.ITEM_KEY], title, model.SHARING_LINK, details))
    return found


async def sync(conn: AsyncConnection, now: datetime) -> dict:
    horizon = now + timedelta(days=max(model.SECRET_MARK_DAYS + model.SHARE_MARK_DAYS))
    wanted = {
        (item.user_id, item.key): item
        for item in [
            *_secret_items(await repository.ending_secrets(conn, horizon), now),
            *_relogin_items(await repository.relogin_accounts(conn)),
            *_share_items(await repository.ending_shares(conn, horizon), now),
        ]
    }
    gone = [row.id for row in await repository.open_items(conn) if (row.user_id, row.key) not in wanted]
    settled = await repository.settle(conn, gone, now)
    kept = await repository.kept_keys(conn, sorted({key for _, key in wanted}))
    told = 0
    for pair, item in wanted.items():
        if pair in kept:
            continue
        await NOTIFIER.notify(
            conn,
            user_id=item.user_id,
            kind="notice",
            notice_kind=model.NOTICE,
            title=item.title,
            details=item.details,
            link=item.link,
        )
        told += 1
    return {"told": told, "settled": settled}


async def sweep(engine: AsyncEngine) -> dict:
    async with UnitOfWork(engine) as conn:
        now = await conn.scalar(select(func.now()))
        return await sync(conn, now)
