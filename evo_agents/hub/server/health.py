"""Health endpoints, without sign-in, and the notice that the hub runs behind nightly."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import nightly as nightly_read
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.plugins.service.store import hub_admin_ids
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

HUB_BEHIND_AFTER = timedelta(hours=24)
UPDATE_LINK = "/admin"


class Nightly(BaseModel):
    commit: str = Field(description="the commit the tag nightly pointed to at the last read")
    version: str | None = Field(description="the package version at that commit; null until it was read")
    read_at: datetime = Field(description="when the hub last read nightly")


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    version: str = Field(description="evo-agents package version")
    schema_revision: str | None = Field(alias="schema", description="Alembic revision applied to the database")
    db: Literal["ok", "unavailable"]
    heartbeat_db: Literal["ok", "busy", "unavailable"] = Field(
        description="the same check on the pool of the workers' heartbeats and claims; busy: the pool shows every connection held, "
        "which leaves the status ok"
    )
    r2: Literal["ok", "unavailable", "unconfigured"] = Field(description="the blob store, by a HeadBucket")
    gateway: Literal["ok", "error", "off"] = Field(description="the model gateway, by its health check")
    broker: Literal["ok", "error", "off"] = Field(
        description="the event bus's broker, by a connection; its error leaves the status ok"
    )
    cache: Literal["ok", "error", "off"] = Field(
        description="the shared cache's Redis, by a PING; its error leaves the status ok"
    )
    failed: list[str] = Field(default_factory=list, description="components that did not answer")
    pools: dict[str, dict[str, int]] = Field(
        default_factory=dict,
        description="per pool (api, heartbeat): max, size (connections held), available, waiting (requests)",
    )
    reaper_last_pass_at: datetime | None = Field(
        default=None,
        description="when the newest pass of the reaper (job hub.recover_runs) that succeeded ended; older than 5 "
        "minutes fails the status as reaper",
    )
    disk_free_gb: float | None = Field(
        default=None,
        description="GiB free on the drive of the api's data directory, the host's own where the hub runs in containers; "
        "null when it was not read. Fails nothing",
    )
    commit: str | None = Field(
        default=None, description="the commit the hub's image was built from, when its build passed EVO_HUB_COMMIT"
    )
    nightly: Nightly | None = Field(
        default=None, description="the tag nightly as the hub last read it; null until a read succeeded"
    )
    behind_nightly: bool | None = Field(
        default=None,
        description="whether the hub runs behind nightly; null while nightly or its version is unread. Fails nothing",
    )
    behind_nightly_since: datetime | None = Field(
        default=None, description="since when the hub runs behind nightly; its hub admins are told after 24 hours"
    )


class Live(BaseModel):
    status: Literal["ok"]


async def nightly_state(conn: AsyncConnection):
    n = tables.hub_nightly
    query = select(n.c.commit_sha, n.c.read_at, n.c.version, n.c.behind_since, n.c.behind_told_at)
    return (await conn.execute(query)).one_or_none()


def build_fields(row) -> dict:
    commit = nightly_read.build_commit()
    if row is None:
        return {"commit": commit, "nightly": None, "behind_nightly": None, "behind_nightly_since": None}
    late = nightly_read.behind(row.commit_sha, row.version, commit)
    return {
        "commit": commit,
        "nightly": Nightly(commit=row.commit_sha, version=row.version, read_at=row.read_at),
        "behind_nightly": late,
        "behind_nightly_since": row.behind_since if late else None,
    }


def _words(row) -> tuple[str, str]:
    theirs = f"{row.version} ({row.commit_sha[:12]})"
    commit = nightly_read.build_commit()
    ours = f"{nightly_read.__version__} ({commit[:12]})" if commit else nightly_read.__version__
    title = f"The hub runs {nightly_read.__version__}, behind nightly {row.version}"
    body = (
        f"The hub runs {ours} and nightly is {theirs}, read at {row.read_at.isoformat()}; it has run behind since "
        f"{row.behind_since.isoformat()}. Deploy nightly to the hub; this notice closes itself once it runs it."
    )
    return title, body


async def tell_behind(engine: AsyncEngine, admins: frozenset[str], now: datetime | None = None) -> dict:
    n, notes = tables.hub_nightly, tables.notifications
    async with UnitOfWork(engine) as conn:
        row = await nightly_state(conn)
        late = None if row is None else nightly_read.behind(row.commit_sha, row.version, nightly_read.build_commit())
        if late is None:
            return {"sent": 0, "closed": 0}
        if late is False:
            closing = (
                update(notes)
                .where(notes.c.notice_kind == runs.HUB_BEHIND_NOTICE, notes.c.read_at.is_(None))
                .values(read_at=now or func.now())
                .returning(notes.c.id)
            )
            closed = len((await conn.execute(closing)).all())
            if row.behind_told_at is not None:
                await conn.execute(update(n).values(behind_told_at=None))
            if closed:
                log.info("the hub caught up with nightly: notices closed", extra={"closed": closed})
            return {"sent": 0, "closed": closed}
        now = now or (await conn.execute(select(func.now()))).scalar_one()
        if row.behind_told_at is not None or row.behind_since is None or now - row.behind_since < HUB_BEHIND_AFTER:
            return {"sent": 0, "closed": 0}
        title, body = _words(row)
        details = {
            "version": nightly_read.__version__,
            "commit": nightly_read.build_commit(),
            "nightly_commit": row.commit_sha,
            "nightly_version": row.version,
            "behind_since": row.behind_since.isoformat(),
        }
        sent = 0
        for admin_id in await hub_admin_ids(conn, admins):
            await NOTIFIER.notify(
                conn,
                user_id=admin_id,
                kind="notice",
                notice_kind=runs.HUB_BEHIND_NOTICE,
                title=title,
                body=body,
                details=details,
                link=UPDATE_LINK,
            )
            sent += 1
        if sent:
            await conn.execute(update(n).values(behind_told_at=now))
            log.warning("the hub runs behind nightly: hub admins told", extra={"sent": sent, **details})
    return {"sent": sent, "closed": 0}
