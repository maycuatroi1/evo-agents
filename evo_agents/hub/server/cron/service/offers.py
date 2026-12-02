"""The cron jobs an agent of a chat thread sets up (plan hub-ideas-from-orca, step 12; ``docs/hub.md``, Cron jobs),
and the quiet end of a run a fire started.

An agent asks for a job of kind agent with ``evo-agents worker cron create`` (POST
/v1/worker/runs/{id}/cron-jobs) or the hub tool ``cron_create``: a name, a cron, a time zone and a prompt. The job's
agent is the run's own and its threads go in the run's chat. The request goes through the checks of any job
(``jobs.checked``: the cron reads, the zone is known, no finer than every 15 minutes, the prompt fits); a refusal is
a 422 with the reason, so the agent can fix it and ask again. Then, in the run's thread:

- when the run's dispatcher lets their runs reach ``runs`` (``users.run_reach``) and is a writer of the project, the
  job is made at once, owned by them and audited ``cron.create`` as theirs, and the hub posts a "Created cron job"
  card;
- otherwise the hub posts a "Proposed cron job" card, an offer (``cron_offers``, audited ``cron.offer``). It holds
  what the agent wrote and nothing changes it after: no route edits an offer. A writer of the project in the chat
  presses Create, which makes exactly that job, owned by them, since what it starts runs under their grant; or Edit,
  which makes a job of their own through the job dialog and links it (``dismiss`` with ``job``); or Dismiss. An offer
  makes one job, a thread holds one open offer at most, and an offer lapses EXPIRY after it was made.

A run a cron job's fire started whose final answer ends with NO_REPLY posts nothing in the thread: its fire is
``quiet`` (``quiet_reply``, which ``chats.service.runs.agent_reply`` asks).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats, cron
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.repository.store import write_event
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.agents import AgentRun, agent_run
from evo_agents.hub.server.chats.service.runs import chat_run, hub_reply
from evo_agents.hub.server.cron.models import CronCard, CronCreated, CronCreateIn, CronJobPut, CronOfferDismiss
from evo_agents.hub.server.cron.repository import core as store
from evo_agents.hub.server.cron.repository import store as cron_store
from evo_agents.hub.server.cron.service import jobs
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import access_of, project_access
from evo_agents.hub.server.runs.service.access_rules import RUNS
from evo_agents.hub.server.security import Principal, holds

log = logging.getLogger(__name__)

EXPIRY = timedelta(days=7)
NEXT_FIRES = 3
NO_REPLY = "NO_REPLY"
NO_REPLY_HINT = (
    "When this fire finds nothing worth telling, end your final answer with NO_REPLY: the hub then posts nothing in "
    "the thread and records the fire as quiet."
)


def next_fires(expr: str, tz: str, count: int = NEXT_FIRES) -> list[datetime]:
    """The next ``count`` fires of ``expr`` in ``tz``, in UTC; none when the hub cannot read it any more."""
    found: list[datetime] = []
    try:
        after = None
        for _ in range(count):
            after = cron.next_fire(expr, tz, after)
            found.append(after)
    except Exception:  # a zone this hub lost: shown without fires, never fired
        return []
    return found


def _put(offer, handle: str | None) -> CronJobPut:
    if handle is None:
        raise Unprocessable(f"the agent of the offer of cron job {offer.name} is gone: no job can message it")
    return CronJobPut(  # pyright: ignore[reportCallIssue]
        cron=offer.cron, timezone=offer.timezone, kind="agent", agent=handle, chat_id=offer.chat_id, prompt=offer.prompt
    )


def _created_text(name: str, expr: str, tz: str, owner: str) -> str:
    return f"Created cron job {name}: `{expr}` ({tz}), owned by {owner}."


def _offer_text(name: str, expr: str, tz: str, project: str, prompt: str) -> str:
    return (
        f"Proposed cron job {name}: `{expr}` ({tz}). A writer of {project} may create it here; it runs as whoever "
        f"presses Create. Prompt:\n\n{prompt}"
    )


async def _make(conn: AsyncConnection, access: ProjectAccess, user: Principal, name: str, body: CronJobPut) -> int:
    """Make job ``name`` of ``body``, owned by ``user``, audited ``cron.create``; its id. 409 when the name is taken."""
    if await cron_store.one(conn, access.project_id, name, lock=True) is not None:
        raise Conflict(f"project {access.name} has a cron job {name} already: choose another name")
    fields = await jobs.checked(conn, access, user, body)
    revision = await cron_store.write(conn, access.project_id, name, fields, user.user_id, None)
    await Auditor.of(conn, user, access).record(audit.CRON_CREATE, f"{access.name} cron={name} revision={revision}")
    job = await cron_store.one(conn, access.project_id, name)
    assert job is not None  # written in this transaction
    return job.id


# The agent's request


async def create(conn: AsyncConnection, run: AgentRun, body: CronCreateIn) -> CronCreated:
    """Make or offer the job ``body`` asks for in the thread of chat run ``run`` (the module's docstring)."""
    found = await chat_run(conn, run.run_id) if run.kind == "chat" else None
    if found is None:
        raise Unprocessable(f"run {run.run_id} is a {run.kind} run: a cron job is set up from a chat run's thread")
    project = await store.project_name(conn, run.project_id)
    owner = run.principal
    access = await project_access(conn, owner, project)
    name, prompt = body.name, body.prompt.strip()
    put = CronJobPut(  # pyright: ignore[reportCallIssue]
        cron=body.cron,
        timezone=body.timezone,
        kind="agent",
        agent=run.profile.handle,
        chat_id=found.chat_id,
        prompt=prompt,
    )
    fields = await jobs.checked(conn, access, owner, put)  # 422 with the reason, before anything is written
    if await cron_store.one(conn, access.project_id, name) is not None:
        raise Unprocessable(f"project {project} has a cron job {name} already: choose another name")
    now = datetime.now(UTC)
    values = {
        "project_id": run.project_id,
        "chat_id": found.chat_id,
        "root_id": found.root_id,
        "run_id": run.run_id,
        "profile_id": run.profile.id,
        "name": name,
        "cron": fields["cron"],
        "timezone": fields["timezone"],
        "prompt": fields["prompt"],
        "expires_at": now + EXPIRY,
    }
    direct = RUNS in await store.run_reach(conn, owner.user_id) and holds(access.role, "writer")
    if direct:
        job_id = await _make(conn, access, owner, name, put)
        offer_id = await store.add_offer(conn, values | {"state": "created", "job_id": job_id, "decided_at": now})
        text = _created_text(name, fields["cron"], fields["timezone"], owner.login)
    else:
        for message_id in await store.expire_offers(conn, found.chat_id, found.root_id, now):
            await write_event(conn, found.chat_id, chats.MESSAGE_CHANGED, {"message_id": message_id})
        if await store.open_offer(conn, found.chat_id, found.root_id) is not None:
            raise Conflict(
                "this thread has an open offer of a cron job already: a writer creates or dismisses it before "
                "another is offered"
            )
        offer_id = await store.add_offer(conn, values)
        await Auditor.of(conn, owner, access).record(audit.CRON_OFFER, f"{project} cron={name} offer={offer_id}")
        text = _offer_text(name, fields["cron"], fields["timezone"], project, fields["prompt"])
    message_id = await hub_reply(conn, found.chat_id, found.root_id, text)
    await store.set_offer(conn, offer_id, {"message_id": message_id})
    log.info(
        "cron job from a chat run",
        extra={"project": project, "cron_job": name, "run_id": run.run_id, "created": direct, "offer": offer_id},
    )
    return CronCreated(
        state="created" if direct else "open",
        offer_id=offer_id,
        project=project,
        name=name,
        message_id=message_id,
        next_fires=next_fires(fields["cron"], fields["timezone"]),
        expires_at=None if direct else values["expires_at"],
    )


async def create_for_run(engine: AsyncEngine, user: Principal, run_id: int, body: CronCreateIn) -> CronCreated:
    """``create`` for run ``run_id``, which the worker of ``user`` holds, in a transaction of its own."""
    async with UnitOfWork(engine) as conn:
        return await create(conn, await agent_run(conn, user, run_id), body)


# A writer's answer to an offer


async def _decided(conn: AsyncConnection, user: Principal, chat_id: int, offer_id: int):
    """(access, offer) of an open offer of chat ``chat_id``, locked, that ``user``, a member of the chat and a writer
    of its project, may answer; 404 or 403 otherwise, 409 when it is not open any more."""
    await chat_access(conn, user, chat_id)
    offer = await store.offer(conn, offer_id, lock=True)
    if offer is None or offer.chat_id != chat_id:
        raise NotFound(f"chat {chat_id} has no offer {offer_id} of a cron job")
    access = await project_access(conn, user, await store.project_name(conn, offer.project_id))
    jobs.writer(access, "creating")
    if offer.state == "open" and offer.expires_at <= datetime.now(UTC):
        await store.set_offer(conn, offer_id, {"state": "expired"})
        await _changed(conn, offer)
        raise Conflict(
            f"the offer of cron job {offer.name} expired on {offer.expires_at:%Y-%m-%d}: ask the agent again"
        )
    if offer.state != "open":
        raise Conflict(f"the offer of cron job {offer.name} is {offer.state}: an offer makes one job")
    return access, offer


async def _changed(conn: AsyncConnection, offer) -> None:
    if offer.message_id is not None:
        await write_event(conn, offer.chat_id, chats.MESSAGE_CHANGED, {"message_id": offer.message_id})


async def _card(conn: AsyncConnection, user: Principal, offer) -> CronCard:
    shown = await cards(conn, user.user_id, [offer.message_id]) if offer.message_id is not None else {}
    card = shown.get(offer.message_id)
    assert card is not None  # the offer's card message is posted with it
    return card


async def accept(engine: AsyncEngine, user: Principal, chat_id: int, offer_id: int) -> CronCard:
    """Create the job of the open offer exactly as it was shown, owned by ``user``; the card after it."""
    async with UnitOfWork(engine) as conn:
        access, offer = await _decided(conn, user, chat_id, offer_id)
        handle = await store.profile_handle(conn, offer.profile_id)
        job_id = await _make(conn, access, user, offer.name, _put(offer, handle))
        now = datetime.now(UTC)
        await store.set_offer(
            conn, offer_id, {"state": "created", "job_id": job_id, "decided_by": user.user_id, "decided_at": now}
        )
        await _changed(conn, offer)
        return await _card(conn, user, await store.offer(conn, offer_id))


async def dismiss(
    engine: AsyncEngine, user: Principal, chat_id: int, offer_id: int, body: CronOfferDismiss
) -> CronCard:
    """Close the open offer: dismissed, or, with ``body.job``, created as that job, which ``user`` made from it
    through the job dialog; the card after it."""
    async with UnitOfWork(engine) as conn:
        access, offer = await _decided(conn, user, chat_id, offer_id)
        values: dict = {"state": "dismissed", "decided_by": user.user_id, "decided_at": datetime.now(UTC)}
        if body.job is not None:
            job = await cron_store.one(conn, access.project_id, body.job)
            if job is None or job.owner_id != user.user_id or job.created_at < offer.created_at:
                raise Unprocessable(
                    f"cron job {body.job} is not one you made from this offer: link a job of yours made since it"
                )
            values |= {"state": "created", "job_id": job.id}
        else:
            await Auditor.of(conn, user, access).record(
                audit.CRON_DISMISS, f"{access.name} cron={offer.name} offer={offer_id}"
            )
        await store.set_offer(conn, offer_id, values)
        await _changed(conn, offer)
        return await _card(conn, user, await store.offer(conn, offer_id))


# The cards in the thread


async def cards(conn: AsyncConnection, reader_id: int, message_ids: list[int]) -> dict[int, CronCard]:
    """message id -> the card of the cron job an agent made or offered there, as person ``reader_id`` sees it."""
    rows = await store.offer_cards(conn, message_ids)
    roles: dict[str, str | None] = {}
    now = datetime.now(UTC)
    out: dict[int, CronCard] = {}
    for row in rows:
        if row.project not in roles:
            access = await access_of(conn, reader_id, row.project)
            roles[row.project] = None if access is None else access.role
        role = roles[row.project]
        state = "expired" if row.state == "open" and row.expires_at <= now else row.state
        job = row.owner_id is not None
        paused = job and row.paused_at is not None
        expr, tz = (row.job_cron, row.job_timezone) if job else (row.cron, row.timezone)
        mine = job and row.owner_id == reader_id and holds(role, "writer")
        out[row.message_id] = CronCard(
            offer_id=row.id,
            state=state,
            project=row.project,
            name=row.name,
            cron=expr,
            timezone=tz,
            prompt=row.prompt,
            agent=row.agent,
            job=job,
            owner=row.owner,
            paused=paused,
            revision=row.revision,
            next_fires=[] if paused or (state != "open" and not job) else next_fires(expr, tz),
            expires_at=row.expires_at,
            decided_by=row.decider,
            can_create=state == "open" and holds(role, "writer"),
            can_manage=mine or (job and holds(role, "admin")),
        )
    return out


# The quiet end of a fire's run


def is_quiet(text: str) -> bool:
    """The final answer ends with NO_REPLY."""
    return text.rstrip().rstrip(".").endswith(NO_REPLY)


async def quiet_reply(conn: AsyncConnection, run_id: int, text: str) -> bool:
    """True when ``text`` is the final answer of a run a cron job's fire started and ends with NO_REPLY: its fire is
    marked quiet, and the caller posts nothing."""
    if not is_quiet(text) or not await store.cron_run(conn, run_id):
        return False
    await store.quiet_fire(conn, run_id)
    log.info("cron fire quiet", extra={"run_id": run_id})
    return True
