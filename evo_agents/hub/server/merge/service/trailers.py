"""The Evo-Principal and Evo-Agent trailers of a run in the body of a pull or merge request the hub opens."""

from __future__ import annotations

import re

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.merge.repository import trailers as repository

PRINCIPAL_TRAILER, AGENT_TRAILER = "Evo-Principal", "Evo-Agent"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


async def lines(conn: AsyncConnection, run_id: int | None) -> list[str]:
    if run_id is None:
        return []
    row = await repository.names(conn, run_id)
    if row is None:
        return []
    found = []
    for key, value in ((PRINCIPAL_TRAILER, row.login), (AGENT_TRAILER, row.handle)):
        if value and not _UNSAFE.search(value):
            found.append(f"{key}: {value}")
    return found


async def block(conn: AsyncConnection, run_id: int | None) -> str:
    found = await lines(conn, run_id)
    return "\n\n" + "\n".join(found) if found else ""
