"""Decisions that ask what an open one asks already (plan decisions-without-owner-waits, a3): no two open decisions of
a project ask a person the same thing. A credential request asks the same as an open one of the project for the same
variable asked of the same person; any other question, as an open one of the same category whose words ask the same
(``likeness``). The later decision is kept, merged into the first (``decisions.merged_into``): its run waits on it as
on any other, but nobody is told of it, the autopilot and the reminders leave it alone, and nobody answers it but
through the first one. When the first is answered, by a person, the autopilot or a rule, each decision merged into it
takes the same answer (``answer_twins``): the option of the same key, the same words, by the same person through the
same channel, in its run's inbox, a parked run resumed. A credential request whose answer gave the owner's secret for
the variable has that secret bound to the project on its run's worker too, as the owner's answer does
(``resolver.bind``). A run that asks again what it asked already asks anew, as before.

The answer takes the locks of the first decision; those of a merged one it takes only when nobody holds them (a run
row, a plan's lock), and leaves the rest to the reaper (``twins_pass``), which hands the answer on later. The reaper
makes one decision ask the person itself when the one it was merged into ended unanswered (its run cancelled or
ended), the others merged into it then, and tells the person asked.

A credential request that asks for the owner's hub account, a wait, an approval, a decision of the hub's own and one
of a local session are never merged: each asks its person itself.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.repository.resolver import chosen_secrets
from evo_agents.hub.server.credentials.service import resolver as credential_resolver
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import DecisionAsk
from evo_agents.hub.server.decisions.service import resume
from evo_agents.hub.server.decisions.service.answers import answer_message, answer_target, card_moved
from evo_agents.hub.server.decisions.service.likeness import same_question
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.service.run_events import write_user_message
from evo_agents.hub.server.runs.service.views import plan_lock_key

log = logging.getLogger("evo_agents.hub.server.decisions")

GIVES_SECRET = (credential_requests.VALUE, credential_requests.FOUND)  # answers that leave the owner a secret for it


def merges(kind: str, body: DecisionAsk) -> bool:
    """Whether a decision ``body`` asks for a run of ``kind`` may be merged into an open one that asks the same."""
    if kind == "local" or body.approval is not None or body.category in runs.HUB_DECISION_CATEGORIES:
        return False
    request = body.credential_request
    return request is None or (request.env_var is not None and not request.hub_account)


async def primary_for(conn: AsyncConnection, project_id: int, run_id: int, asked: int, body: DecisionAsk) -> int | None:
    """The open decision of another run of the project than ``run_id`` that asks what ``body`` asks of ``asked`` (as
    the module says), its row locked until the transaction ends; None for none. Takes the lock of the project's
    questions first (``repository.lock_asks``), so two runs that ask at once find each other."""
    await repository.lock_asks(conn, project_id)
    request = body.credential_request
    rows = await repository.open_primaries(conn, project_id, run_id, body.category, request is not None, asked)
    for row in rows:
        if request is not None:
            if (row.credential_request or {}).get("env_var") != request.env_var:
                continue
            if (row.credential_request or {}).get("hub_account"):
                continue
        elif not same_question(row.question, body.question):
            continue
        if await repository.lock_open_primary(conn, row.id):
            return row.id
    return None


def _option(options: list[dict], key: str | None) -> dict | None:
    return None if key is None else next((option for option in options if option["key"] == key), None)


async def _try_lock_plan(conn: AsyncConnection, project_id: int, plan_id: str) -> bool:
    key = func.hashtextextended(plan_lock_key(project_id, plan_id), 0)
    return bool((await conn.execute(select(func.pg_try_advisory_xact_lock(key)))).scalar_one())


async def _locked(conn: AsyncConnection, twin_id: int, primary_id: int, row):
    """(run id, its state, its kind) of decision ``twin_id`` once its plan's lock, its run's row and its own row are
    held, as an answer takes them; None when another holds one of them or it is no longer merged into
    ``primary_id``."""
    if row.plan_id is not None and not await _try_lock_plan(conn, row.project_id, row.plan_id):
        return None
    held = await repository.try_lock_run(conn, row.run_id)
    if held is None or await repository.run_of_decision(conn, twin_id) != row.run_id:
        return None
    if not await repository.try_lock_twin(conn, twin_id, primary_id):
        return None
    return row.run_id, held.state, held.kind


async def _bind_secret(conn: AsyncConnection, twin_id: int, run_id: int, row, source) -> str | None:
    """Bind to the project on the run's worker the owner's secret for the variable a credential request asks, as the
    answer of the one it is merged into gave the owner one (``GIVES_SECRET``, by the owner); the secret's name, None
    when nothing was bound."""
    request = row.credential_request
    if request is None or source.answer_option not in GIVES_SECRET or source.answered_by != row.dispatched_by:
        return None
    env_var = request.get("env_var")
    found = await chosen_secrets(conn, row.dispatched_by, env_var, row.project_id, run_id)
    if not found or any(secret.bound for secret in found):
        return None
    proposed = request.get("secret_name")
    chosen = min(found, key=lambda secret: (secret.name != proposed, secret.name))
    await credential_resolver.bind(
        conn,
        secret_id=chosen.id,
        owner_id=row.dispatched_by,
        project_id=row.project_id,
        run_id=run_id,
        decision_id=twin_id,
        by="owner",
    )
    return chosen.name


def _words(primary_id: int, source, chosen: dict | None, bound: str | None, env_var: str | None) -> str:
    """The answer a merged decision takes: the words of the one it is merged into, saying which one."""
    said = [
        f"Decision #{primary_id} asked the same and was answered"
        + ("." if chosen else f": {source.answer_option or 'words alone'}.")
    ]
    if source.answer_text:
        said.append(source.answer_text.strip())
    if bound is not None:
        said.append(
            f"The hub bound the owner's secret {bound}, which sets {env_var}, to the project on this run's worker: "
            f"read the run's leases again with `{credential_requests.ENV_COMMAND}`."
        )
    return runs.clip("\n\n".join(said), runs.MAX_ANSWER_BYTES)


async def answer_twin(conn: AsyncConnection, twin_id: int, primary_id: int, source) -> bool:
    """Hand decision ``twin_id``, merged into ``primary_id``, the answer ``source`` of that one
    (``repository.answer_source``), in the caller's transaction, as the module says; whether it did (not when a lock
    it needs is held, or its run takes no answer)."""
    row = await repository.twin_row(conn, twin_id)
    locked = await _locked(conn, twin_id, primary_id, row)
    if locked is None:
        return False
    run_id, run_state, kind = locked
    if run_state != "parked" and run_state not in runs.MESSAGE_STATES:
        return False
    chosen = _option(row.options, source.answer_option)
    bound = await _bind_secret(conn, twin_id, run_id, row, source)
    env_var = None if row.credential_request is None else row.credential_request.get("env_var")
    words = _words(primary_id, source, chosen, bound, env_var)
    option = None if chosen is None else chosen["key"]
    await repository.answered(conn, twin_id, option=option, words=words, by=source.answered_by, via=source.answered_via)
    await card_moved(conn, twin_id)
    text = answer_message(twin_id, row.category, row.question, chosen, words)
    inbox_run, ended = run_id, None
    if chosen is not None and resume.ends_run(chosen):  # an option that ends the run ends this one too
        who = source.answered_login or "the hub"
        ended = await resume.end_by_answer(conn, None, run_id, run_state, twin_id, chosen, who)
    elif await resume.resumes(conn, run_id, run_state, kind):
        why = f"as decision #{primary_id}, which asked the same as #{twin_id}, was answered"
        inbox_run = await resume.resume_parked(conn, None, run_id, why, woken_by=text)
    sender = source.answered_by if source.answered_by is not None else row.dispatched_by
    message_id = await repository.insert_inbox(conn, inbox_run, sender, text, twin_id)
    who = source.answered_login or "hub"
    await write_user_message(
        conn, inbox_run, {"text": text, "from": who, "message_id": message_id, "decision_id": twin_id}
    )
    target = answer_target(row.name, row.plan_id, row.step_key, twin_id, run_id, option, kind)
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    if ended is not None:
        target += f" ends_run={ended}"
    by = source.answered_via or (f"user:{source.answered_login}" if source.answered_login else "hub")
    target += f" by={by} twin_of=decision:{primary_id}"
    await Auditor(conn, row.project_id).record(audit.DECISION_ANSWER, target)
    log.info("decision answered as its twin", extra={"decision_id": twin_id, "twin_of": primary_id, "run_id": run_id})
    return True


async def answer_twins(conn: AsyncConnection, primary_id: int) -> int:
    """Hand each open decision merged into ``primary_id``, just answered in the caller's transaction, its answer;
    how many took it (the others, the reaper hands it later)."""
    twins = await repository.open_twins(conn, primary_id)
    if not twins:
        return 0
    source = await repository.answer_source(conn, primary_id)
    if source.state != "answered":
        return 0
    return sum([await answer_twin(conn, twin_id, primary_id, source) for twin_id in twins])


async def _promote(conn: AsyncConnection, twin_id: int, primary_id: int) -> bool:
    """Decision ``twin_id`` asks its person itself, as decision ``primary_id`` it was merged into ended unanswered;
    the person asked is told of it as of a new decision. Whether it did."""
    if not await repository.try_lock_twin(conn, twin_id, primary_id):
        return False
    await repository.promote(conn, twin_id, primary_id)
    row = await repository.twin_row(conn, twin_id)
    others = await repository.merged_count(conn, twin_id)
    also = f" ({others} more runs ask the same and take its answer)" if others else ""
    await NOTIFIER.notify(
        conn,
        user_id=row.asked,
        kind="decision",
        project_id=row.project_id,
        run_id=row.run_id,
        decision_id=twin_id,
        title=f"Run #{row.run_id} asks: {NOTIFIER.one_line(row.question)}",
        body=f"{row.question.strip()}\n\n{row.category} decision in project {row.name}: decision #{primary_id}, "
        f"which asked the same, ended unanswered{also}.",
        link=NOTIFIER.decision_link(twin_id),
    )
    await card_moved(conn, twin_id)
    return True


async def twins_pass(engine: AsyncEngine, batch: int) -> int:
    """The reaper's pass over the open decisions merged into one no longer open: each takes its answer, or, when it
    ended unanswered, the oldest asks the person itself; each in a transaction of its own. How many moved."""
    async with UnitOfWork(engine) as conn:
        orphans = await repository.orphan_twins(conn, batch)
    moved = 0
    promoted: set[int] = set()
    for twin_id, primary_id, state in orphans:
        async with UnitOfWork(engine) as conn:
            if state == "answered":
                source = await repository.answer_source(conn, primary_id)
                moved += await answer_twin(conn, twin_id, primary_id, source)
            elif primary_id not in promoted and await _promote(conn, twin_id, primary_id):
                promoted.add(primary_id)
                moved += 1
    return moved


__all__ = ["answer_twin", "answer_twins", "merges", "primary_for", "twins_pass"]
