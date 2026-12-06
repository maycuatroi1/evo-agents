"""The chat of an author run: the agent's and owner's messages and the wait for a reply."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import author
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.author import WAITING_TITLE, ChatMessage, RunChat, chat_link
from evo_agents.hub.server.chats.repository import author as store
from evo_agents.hub.server.chats.service import length
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.runs.service.audits import audit_run
from evo_agents.hub.server.runs.service.controls import owned_run
from evo_agents.hub.server.runs.service.plan_runs import held_plan_run
from evo_agents.hub.server.runs.service.state import move_run, write_event
from evo_agents.hub.server.runs.service.views import readable_run, run_view
from evo_agents.hub.server.security import Principal


async def post_chat(engine: AsyncEngine, user: Principal, run_id: int, text: str) -> tuple[int, str | None]:
    async with UnitOfWork(engine) as conn:
        _, row = await held_plan_run(conn, user, run_id, lock=True, kinds=runs.RUN_KINDS)
        if row.kind == "chat":
            from evo_agents.hub.server.chats.service.runs import agent_reply

            back = await length.sent_back(conn, run_id, text)
            if back is not None:
                return await length.last_seq(conn, run_id), back
            seq = await agent_reply(conn, run_id, text)
            await length.posted(conn, run_id, None, text)
            return seq, None
        if row.kind != "author":
            raise HTTPException(404, f"run {run_id} is not an author run: only an author run has a chat")
        return await write_event(conn, run_id, {"text": text, "chat": author.CHAT_AGENT}), None


async def notify_waiting(conn: AsyncConnection, run_id: int) -> int | None:
    from evo_agents.hub.server.notifications.service.notifier import (
        NOTIFIER,
    )

    found = await store.waiting_run(conn, run_id)
    said = await store.last_said(conn, run_id)
    await store.read_waiting(conn, found.dispatched_by, run_id)
    if await store.decision_open(conn, run_id):
        return None
    details = {"plan_id": found.plan_id, "plan_revision": found.plan_revision} if found.plan_id else None
    return await NOTIFIER.notify(
        conn,
        user_id=found.dispatched_by,
        kind="notice",
        notice_kind="author_waiting",
        project_id=found.project_id,
        run_id=run_id,
        title=WAITING_TITLE.format(id=run_id),
        body=said,
        details=details,
        link=chat_link(found.name, run_id),
    )


async def read_chat(engine: AsyncEngine, user: Principal, project: str, run_id: int, sink: str | None) -> RunChat:
    async with UnitOfWork(engine) as conn:
        await readable_run(conn, user, project, run_id, sink)
        kind = await store.kind_of(conn, run_id)
        if kind != "author":
            raise HTTPException(404, f"run {run_id} is a {kind} run: only an author run has a chat")
        rows = await store.messages(conn, run_id, author.MAX_CHAT_MESSAGES + 1)
        latest = await store.latest(conn, run_id)
        more = len(rows) > author.MAX_CHAT_MESSAGES
        shown = [
            ChatMessage(**{**row._mapping, "attachments": row.attachments or []})
            for row in reversed(rows[: author.MAX_CHAT_MESSAGES])
        ]
        return RunChat(
            run_id=latest.id,
            state=latest.state,
            status=author.chat_status(latest.state),
            owner=latest.login,
            plan_id=latest.plan_id,
            plan_revision=latest.plan_revision,
            messages=shown,
            more=more,
        )


async def finish(engine: AsyncEngine, user: Principal, project: str, run_id: int) -> tuple[Run, bool]:
    async with UnitOfWork(engine) as conn:
        access, row = await owned_run(conn, user, project, run_id, "end the chat of")
        state, kind = row[2], row[11]
        if kind not in ("author", "browser"):
            article = "an" if kind[:1] in "aeiou" else "a"
            raise HTTPException(
                409,
                f"run {run_id} is {article} {kind} run: only an author run has a chat to end, and a login session "
                "its Save; cancel it instead",
            )
        if state in runs.TERMINAL_STATES:
            raise HTTPException(409, f"run {run_id} is {state}: its chat is over")
        if state == "queued":
            raise HTTPException(
                409, f"run {run_id} is queued: its agent has not started, so it has no chat to end; cancel it instead"
            )
        if state == "parked":
            reason = f"{user.login} ended the chat"
            await move_run(conn, run_id, "parked", "done", "owner", reason=reason, token_id=user.token_id)
        elif not await store.ask_finish(conn, run_id):
            return await run_view(conn, run_id), False
        await audit_run(conn, user, access, audit.RUN_FINISH, f"{project}/author run:{run_id}")
        return await run_view(conn, run_id), True
