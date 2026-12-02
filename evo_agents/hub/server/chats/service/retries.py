"""Retry turn: a chat run whose turn failed or was lost, run again on exactly the message that woke it.

The thread draws such a turn as one line (``chats.service.turns``), with a Retry turn button for the person whose
message woke it. The hub hands that message again as it handed it first (``runs.hand_work``): the session's run goes on
in its session when its cause lets it (``chat_runs.goes_on``), else a new session starts on a fitting worker. This is
a route of its own, not a rerun: ``runs.service.controls.rerun_run`` refuses a chat run on purpose, as a chat run's
next turn is a run of the thread's session, which only ``hand_work`` makes. Only the latest run of the session may be
retried: once another turn of the agent ran in the thread, a retry would answer an old message out of turn.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import dispatch_credential
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.runs import Hand
from evo_agents.hub.server.chats.models.views import TurnRetry
from evo_agents.hub.server.chats.repository import runs as run_store
from evo_agents.hub.server.chats.repository import turns as store
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.runs import chat_run, hand_work, run_profile
from evo_agents.hub.server.security import Principal

RETRY_STATES = ("failed", "lost")


async def retry_turn(engine: AsyncEngine, user: Principal, chat_id: int, run_id: int) -> TurnRetry:
    """Run the failed turn of chat run ``run_id`` of chat ``chat_id`` again on the message that woke it (see the
    module's docstring). 404 for no such run of the chat, 403 for anyone but the person at its origin, 409 for a run
    that did not fail, was woken by an agent's message, is no longer the latest of its session, or whose message
    reaches no run now."""
    async with UnitOfWork(engine) as conn:
        chat = await chat_access(conn, user, chat_id)
        row = await store.waking_message(conn, chat_id, run_id)
        found = await chat_run(conn, run_id) if row is not None else None
        if row is None or found is None:
            raise HTTPException(404, f"chat {chat_id} has no chat run {run_id}")
        if row.state not in RETRY_STATES:
            raise HTTPException(409, f"run {run_id} is {row.state}: only a turn that failed or was lost is retried")
        if row.author_user_id is None:
            raise HTTPException(409, f"run {run_id} was woken by an agent's message, which only that agent sends again")
        if found.dispatcher_id != user.user_id:
            raise HTTPException(403, f"only {found.dispatcher}, whose message woke run {run_id}, may retry its turn")
        latest = await run_store.latest_session(conn, chat_id, found.root_id, found.dispatched_by, found.profile_id)
        if latest is not None and latest.id != run_id:
            raise HTTPException(
                409, f"run #{latest.id} of the agent ran in this thread after run {run_id}: write to it again instead"
            )
        hand = Hand(
            chat,
            found.message_id,
            found.root_id,
            await run_profile(conn, run_id),
            user.user_id,
            user.login,
            dispatch_credential(user.kind),
            1,
            user.login,
            row.body,
        )
        new_id, why = await hand_work(conn, hand)
        if new_id is None:
            raise HTTPException(409, f"the turn of run {run_id} was not retried: {why}")
    return TurnRetry(run_id=new_id, of_run_id=run_id)
