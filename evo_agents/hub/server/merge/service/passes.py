"""An admin's pass of a merge request held at gate 3 for a person (docs/merge-queue.md, The gates)."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server import audit
from evo_agents.hub.server.merge.models.passes import AUDIT_REASON_CHARS, MAX_REASON_CHARS, PERSON, Pass
from evo_agents.hub.server.merge.repository import gate as queue
from evo_agents.hub.server.merge.repository.passes import standing
from evo_agents.hub.server.merge.service.access import admin_only


async def pass_hold(conn: AsyncConnection, user, access, queue_id: int, reason: str):
    admin_only(user, access)
    row = await queue.row_of(conn, queue_id, lock=True)
    if row is None or row.project_id != access.project_id:
        raise HTTPException(404, f"project {access.name} has no merge request {queue_id} in its merge queue")
    refused = merge_gate.pass_refusal(row.state, row.reason, row.source)
    if refused is not None:
        raise HTTPException(409, f"no person passes !{row.iid} of {row.repo}: {refused}")
    text = " ".join((reason or "").split())[:MAX_REASON_CHARS]
    if not text:
        raise HTTPException(422, "a pass needs a reason: why the hold may go on")
    gate = merge_gate.held_at(row.reason)
    await queue.set_row(conn, row.id, state="gating", reason=None)
    detail = {PERSON: user.login, "held": row.reason}
    line = merge_gate.pass_line(user.login, text)
    await queue.record(conn, row, "gate", gate=gate, passed=True, reason=line, sha=row.head_sha, detail=detail)
    target = f"{access.name}/{row.repo} !{row.iid} gate={gate} sha={row.head_sha} reason={text[:AUDIT_REASON_CHARS]}"
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=audit.MERGE_PASS,
        target=target,
        project_id=access.project_id,
    )
    return await queue.row_of(conn, row.id)


async def covers(conn: AsyncConnection, row) -> Pass | None:
    found = await standing(conn, row.id, 3)
    if found is None or row.head_sha is None or found.sha != row.head_sha:
        return None
    return found


async def passes(
    engine: AsyncEngine, row_id: int, why: str, *, sha: str | None = None, same_patch: bool = False
) -> tuple[str, dict] | None:
    async with engine.begin() as conn:
        found = await standing(conn, row_id, 3)
    if found is None or not (same_patch or (sha is not None and found.sha == sha)):
        return None
    return merge_gate.reason_line(f"{why}; {found.line}"), {"pass": found.id, "passed_by": found.login}
