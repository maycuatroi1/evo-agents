"""An admin's pass of a merge request held at gate 3 for a person, and the notice that asks for it
(docs/merge-queue.md, The gates)."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server import audit
from evo_agents.hub.server.merge.models.passes import AUDIT_REASON_CHARS, MAX_REASON_CHARS, NOTICE, PERSON, Pass
from evo_agents.hub.server.merge.models.post_merge import link, short
from evo_agents.hub.server.merge.repository import gate as queue
from evo_agents.hub.server.merge.repository.passes import read_held, standing, told
from evo_agents.hub.server.merge.repository.post_merge import admins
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
    await read_held(conn, access.project_id, row.id)
    return await queue.row_of(conn, row.id)


async def tell_held(
    conn: AsyncConnection, row, gate: int, reason: str, sha: str | None, signs: Sequence[str] = ()
) -> None:
    from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

    held = {"queue_id": row.id, "sha": sha, "held": reason}
    if await told(conn, row.project_id, held):
        return
    project = await queue.project_name(conn, row.project_id)
    kinds = sorted(set(signs))
    command = f'evo-agents hub merge pass {row.repo} {row.iid} --reason "..." --project {project}'
    lines = [
        f"The merge queue of {row.repo} in project {project} holds merge request !{row.iid} at its head "
        f"{short(sha)}: {reason}.",
    ]
    if kinds:
        lines += ["", f"Signs: {', '.join(kinds)}."]
    lines += [
        "",
        "It waits for a person: an admin who reads the diff and finds the signs are the work asked for passes the "
        "hold with a reason, and the queue goes on from this gate. A new push gates it again.",
        "",
        f"    {command}",
    ]
    if row.web_url:
        lines += ["", row.web_url]
    title = f"!{row.iid} of {row.repo} waits for an admin's pass at gate {gate} ({merge_gate.GATES[gate]})"
    details = {**held, "repo": row.repo, "branch": row.target_branch, "commits": [sha] if sha else []}
    details |= {"iid": row.iid, "gate": gate, "signs": kinds, "command": command}
    for user_id in await admins(conn, row.project_id):
        await NOTIFIER.notify(
            conn,
            user_id=user_id,
            kind="notice",
            notice_kind=NOTICE,
            project_id=row.project_id,
            title=title,
            body="\n".join(lines),
            details=details,
            link=link(project),
        )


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
