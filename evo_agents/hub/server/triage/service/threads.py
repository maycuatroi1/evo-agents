"""The thread a failed or stale run opens in its project's triage chat, with no model call."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats, features, triage_rules
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import remote_failures
from evo_agents.hub.server.chats.models.runs import Hand
from evo_agents.hub.server.chats.repository.store import insert_mentions
from evo_agents.hub.server.chats.service.messages import resolve_mentions
from evo_agents.hub.server.chats.service.posting import insert_message
from evo_agents.hub.server.chats.service.runs import hand_mentions, hub_reply
from evo_agents.hub.server.hub_admin.service import settings as hub_settings
from evo_agents.hub.server.profile_store import ensure_default
from evo_agents.hub.server.runs.service.state import RunStep, run_step
from evo_agents.hub.server.security import MACHINE, Principal
from evo_agents.hub.server.triage.models.threads import (
    KINDS,
    STALE_BATCH,
    STALE_CAUSE,
    About,
    Thread,
    install_lines,
    thread_at,
)
from evo_agents.hub.server.triage.repository import threads as store
from evo_agents.hub.server.triage.service.chats import chat_of, joined, person
from evo_agents.hub.server.triage.service.facts import (
    candidates,
    chain_of,
    diagnosis,
    head_lines,
    install_worker,
    no_account,
)

log = logging.getLogger(__name__)


async def thread_of(conn: AsyncConnection, run_id: int) -> Thread | None:
    row = await store.triage_row(conn, run_id)
    return None if row is None else thread_at(row.chat_id, row.root_message_id)


async def on_failed(conn: AsyncConnection, found: RunStep) -> Thread | None:
    if found.kind not in KINDS or found.project_id is None:
        return None
    if found.failure_cause == remote_failures.REMOTE_UNAVAILABLE:
        return None
    led = await orchestrated(conn, found, stale=False)
    if led is not None:
        return led
    try:
        async with conn.begin_nested():
            return await open_thread(conn, found)
    except Exception as exc:  # a thread is a help: nothing inside it may undo the failure it is about
        log.warning(
            "triage thread not opened",
            extra={"run_id": found.run_id, "error": f"{type(exc).__name__}: {exc}"},
        )
        return None


async def orchestrated(conn: AsyncConnection, found: RunStep, *, stale: bool) -> Thread | None:
    from evo_agents.hub.server.orchestrator.service import threads as orchestrator

    if await thread_of(conn, found.run_id) is not None:
        return None
    opened = await orchestrator.on_run(conn, found, head_lines(found, False, stale=stale), stale=stale)
    return None if opened is None else thread_at(opened.chat_id, opened.root_id)


async def due(conn: AsyncConnection, project_id: int) -> bool:
    instance, _ = await hub_settings.feature_values(conn)
    if not features.enabled(features.BY_ID["chats"], instance):
        return False
    return await store.triage_enabled(conn, project_id)


async def project_thread(
    conn: AsyncConnection, project_id: int, project: str, owner_id: int, body: str
) -> Thread | None:
    if not await due(conn, project_id):
        return None
    owner = await person(conn, owner_id)
    await store.lock(conn, project_id)
    profile = await ensure_default(conn, project_id)
    chat = await joined(conn, About(project_id, project), owner, profile, None)
    message_id, _ = await insert_message(
        conn, chat, runs.clip(body, chats.MAX_MESSAGE_BYTES - 200), thread_root_id=None
    )
    log.info("triage thread opened", extra={"project": project, "chat_id": chat.chat_id, "message_id": message_id})
    return thread_at(chat.chat_id, message_id)


async def asking_thread(
    conn: AsyncConnection, project_id: int, project: str, owner_id: int, body: str
) -> tuple[Thread, int | None] | None:
    if not await due(conn, project_id):
        return None
    owner = await person(conn, owner_id)
    await store.lock(conn, project_id)
    profile = await ensure_default(conn, project_id)
    chat = await joined(conn, About(project_id, project), owner, profile, None)
    text = runs.clip(body, chats.MAX_MESSAGE_BYTES - 200) + f"\n\n@{profile.handle}"
    message_id, _ = await insert_message(conn, chat, text, thread_root_id=None)
    agent_run = await ask_agent(conn, None, chat, profile, owner, message_id, text)
    log.info("triage thread opened", extra={"project": project, "chat_id": chat.chat_id, "agent_run_id": agent_run})
    return thread_at(chat.chat_id, message_id), agent_run


async def asking_reply(
    conn: AsyncConnection, project_id: int, project: str, owner_id: int, thread: Thread, body: str
) -> tuple[Thread, int | None] | None:
    if not await due(conn, project_id):
        return None
    owner = await person(conn, owner_id)
    await store.lock(conn, project_id)
    profile = await ensure_default(conn, project_id)
    chat = await joined(conn, About(project_id, project), owner, profile, None)
    if chat.chat_id != thread.chat_id:
        return None
    text = runs.clip(body, chats.MAX_MESSAGE_BYTES - 200) + f"\n\n@{profile.handle}"
    message_id, _ = await insert_message(conn, chat, text, thread_root_id=thread.root_id)
    agent_run = await ask_agent(conn, None, chat, profile, owner, message_id, text, root_id=thread.root_id)
    log.info(
        "triage thread asked again", extra={"project": project, "chat_id": chat.chat_id, "agent_run_id": agent_run}
    )
    return thread, agent_run


async def tell_thread(conn: AsyncConnection, run_id: int, body: str) -> tuple[Thread, int | None] | None:
    thread = await thread_of(conn, run_id)
    if thread is None:
        return None
    agent_run = await store.agent_run_of(conn, run_id)
    await hub_reply(conn, thread.chat_id, thread.root_id, runs.clip(body, chats.MAX_MESSAGE_BYTES - 200))
    return thread, agent_run


async def ask_agent(
    conn: AsyncConnection,
    found: RunStep | None,
    chat,
    profile,
    owner: Principal,
    message_id: int,
    body: str,
    *,
    root_id: int | None = None,
    on_worker: int | None = None,
) -> int | None:
    kept, _, _ = await resolve_mentions(conn, chat, owner, [profile.handle])
    via = MACHINE if found is None else await store.dispatched_via(conn, found.run_id, MACHINE)
    root = message_id if root_id is None else root_id
    hand = Hand(
        chat, message_id, root, profile, owner.user_id, owner.login, via, 1, "the hub", body, on_worker=on_worker
    )
    await hand_mentions(conn, hand, kept)
    await insert_mentions(conn, message_id, kept)
    refusals = [mention["refusal"] for mention in kept if mention["refusal"]]
    if refusals:
        await hub_reply(conn, chat.chat_id, root, "\n".join(refusals))
    return next((mention.get("run_id") for mention in kept if mention.get("run_id")), None)


async def open_thread(conn: AsyncConnection, found: RunStep, *, stale: bool = False) -> Thread | None:
    existing = await thread_of(conn, found.run_id)
    if existing is not None or not await due(conn, found.project_id):  # pyright: ignore[reportArgumentType]
        return existing
    owner = await person(conn, found.dispatcher_id)
    chat, profile = await chat_of(conn, found, owner)
    inferred = False if stale else await store.cause_inferred(conn, found.run_id)
    depth, _ = await chain_of(conn, found.run_id)
    full = depth >= triage_rules.RERUN_CAP
    waiting = None if full or stale else await no_account(conn, found)
    lines = head_lines(found, inferred, stale=stale)
    if stale or found.failure_cause == "lease_lost":
        lines += await diagnosis(conn, found)
    if stale:
        lines.append(
            "The agent of this thread may ask its worker to stop it (`evo-agents worker triage cancel`) and, once it "
            "has ended, run it again on a fit worker (`evo-agents worker triage rerun`)."
        )
    lines += await candidates(conn, found, await store.role_of(conn, owner.user_id, found.project_id), chat)  # pyright: ignore[reportArgumentType]
    if full:
        lines.append(
            f"The hub ran this step again {depth} times by itself already, the most: it asks no agent, and the "
            "owner decides."
        )
    elif waiting is not None:
        lines.append(waiting)
    ask = not full and waiting is None
    install = await install_worker(conn, found) if ask and not stale else None
    if install is not None:
        lines += install_lines(install[1], install[2])
    on_worker = None if install is None else install[0]
    body = runs.clip("\n".join(lines), chats.MAX_MESSAGE_BYTES - 200) + (f"\n\n@{profile.handle}" if ask else "")
    message_id, _ = await insert_message(conn, chat, body, thread_root_id=None)
    agent_run = (
        await ask_agent(conn, found, chat, profile, owner, message_id, body, on_worker=on_worker) if ask else None
    )
    await store.insert_run_triage(
        conn,
        run_id=found.run_id,
        chat_id=chat.chat_id,
        root_message_id=message_id,
        cause=STALE_CAUSE if stale else found.failure_cause,
        cause_inferred=inferred,
        agent_run_id=agent_run,
        chain_depth=depth,
    )
    log.info(
        "triage thread opened",
        extra={"run_id": found.run_id, "chat_id": chat.chat_id, "agent_run_id": agent_run, "stale": stale},
    )
    return thread_at(chat.chat_id, message_id)


async def on_stale(conn: AsyncConnection, found: RunStep) -> Thread | None:
    if found.kind not in KINDS or found.project_id is None:
        return None
    led = await orchestrated(conn, found, stale=True)
    if led is not None:
        return led
    try:
        async with conn.begin_nested():
            return await open_thread(conn, found, stale=True)
    except Exception as exc:
        log.warning(
            "stale triage thread not opened",
            extra={"run_id": found.run_id, "error": f"{type(exc).__name__}: {exc}"},
        )
        return None


async def open_stale(engine: AsyncEngine, batch: int = STALE_BATCH) -> int:
    async with engine.connect() as conn:
        found = await store.stale_ids(conn, batch)
    opened = 0
    for run_id in found:
        async with engine.begin() as conn:
            if not await store.lock_stale(conn, run_id):
                continue
            thread = await on_stale(conn, await run_step(conn, run_id))
            opened += thread is not None
    return opened
