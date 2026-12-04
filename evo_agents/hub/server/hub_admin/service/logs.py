"""The log files of the hub's services for a hub admin (``evo_agents.hub.server.hub_admin.routes.admin``, GET
/v1/admin/logs): each read adds a ``logs.read`` audit row naming the service, the window and the text searched for,
then reads the files (``evo_agents.hub.log_files.read``) off the event loop. Every line goes through the hub's
masking again (``evo_agents.hub.log.scrub``), which knows the secrets registered since the line was written, and the
text searched for is matched against the masked line, so a search never tells whether a secret is there."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub import log_files
from evo_agents.hub.log import MASK, scrub
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.hub_admin.models.logs import MAX_SINCE_DAYS, LogLine, LogLines

UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def duration(since: str) -> timedelta:
    """``72h`` as a timedelta; 422 past MAX_SINCE_DAYS."""
    window = timedelta(**{UNITS[since[-1]]: int(since[:-1])})
    if window > timedelta(days=MAX_SINCE_DAYS):
        raise HTTPException(422, f"since must be at most {MAX_SINCE_DAYS}d: the hub keeps no older log files")
    return window


def matcher(grep: str | None):
    """The masked text of a line that holds ``grep``, any case, or None; every line, masked, without ``grep``."""
    needle = (grep or "").casefold()

    def keep(text: str) -> str | None:
        # masking only replaces text with the mask, so a line without the needle stays without it, unless the needle
        # holds a character of the mask
        if needle and MASK[0] not in needle and needle not in text.casefold():
            return None
        masked = scrub(text)
        return masked if needle in masked.casefold() else None

    return keep


async def read(engine: AsyncEngine, user, service: str, since: str, grep: str | None, limit: int) -> LogLines:
    """The newest ``limit`` lines of ``service`` within ``since`` that hold ``grep``, with the audit row of the read;
    503 when the hub keeps no log files."""
    window = duration(since)
    root = log_files.directory()
    if root is None:
        raise HTTPException(503, f"this hub keeps no log files: set {log_files.DIR_VARIABLE} on its services")
    searched = f" grep={json.dumps(scrub(grep), ensure_ascii=False)}" if grep else ""
    async with UnitOfWork(engine) as conn:
        target = f"service={service} since={since}{searched}"
        await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=audit.LOGS_READ, target=target)
    lines, truncated = await asyncio.to_thread(log_files.read, root / service, window, limit, matcher(grep))
    return LogLines(
        lines=[LogLine(at=line.at, service=service, process=line.process, text=line.text) for line in lines],
        truncated=truncated,
    )
