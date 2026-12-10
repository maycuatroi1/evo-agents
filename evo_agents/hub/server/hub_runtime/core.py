"""The hub runtime: turns of chat and member task runs of agents whose profile runs on the hub."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agent_accounts.service.mask import mask_run, mask_values
from evo_agents.hub.server.chats.service import length
from evo_agents.hub.server.chats.service.prompts import chat_prompt
from evo_agents.hub.server.chats.service.runs import agent_reply, chat_run
from evo_agents.hub.server.context_rules import with_rules
from evo_agents.hub.server.gateway.client.omniroute import GatewayClient, GatewayError, GatewayOff
from evo_agents.hub.server.gateway.models.accounts import Asker
from evo_agents.hub.server.gateway.models.sync import NAME as GATEWAY_CONNECTION
from evo_agents.hub.server.gateway.service import accounts as gateway_accounts
from evo_agents.hub.server.gateway.service.leases import used_with
from evo_agents.hub.server.hub_admin.models.dlp_policy import Blocked
from evo_agents.hub.server.hub_admin.service.dlp_policy import Call, enforce_json
from evo_agents.hub.server.hub_runtime import events as hub_run_events
from evo_agents.hub.server.hub_runtime import images as hub_images
from evo_agents.hub.server.hub_runtime import tools as hub_tools
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.orchestrator.service import threads as orchestrator
from evo_agents.hub.server.profile_store import by_id, version_rules
from evo_agents.hub.server.runs.service.state import evidence, move_run, run_step
from evo_agents.hub.server.systems.service import traces as system_traces
from evo_agents.hub.spend_store import write_figures
from evo_agents.hub.system import context as system_context
from evo_agents.hub.system import spec as system_spec
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tasks import runs as task_runs

log = logging.getLogger(__name__)

TURN_SECONDS = 180
MAX_ROUNDS = 8
LEASE_MARGIN_SECONDS = 120
KEY_GRACE_SECONDS = 300
KEY_NAME = "evo-hub-run-{run_id}"
CAP_NOTICE = "system_daily_cap"
DEADLOCK = "40P01"
DEADLOCK_TRIES = 3
PARKED = "it waits for the answer of an agent it asked, which resumes it"
OFF = (
    "The hub runtime is not configured: this hub has no model gateway (EVO_HUB_GATEWAY_SECRET, docs/hub.md section "
    "Hub runtime), so @{handle}, an agent that runs on the hub, cannot answer here."
)
ON_HUB = """# On the hub

You run on the hub, without a worker, a checkout or a shell: the commands above are tools you call.

- `evo-agents worker chat post`: the tool chat_post. `--interactive` with an HTML file: the tool interactive_answer,
  with the same rules.
- `evo-agents worker agent ask`: the tool agent_ask, with the same brief. `evo-agents worker agent forward`: the tool
  agent_forward. `evo-agents worker escalate`: the tool escalate, with the same brief.
- The knowledge graph: the tool kg_search. A memory of the project: the tool memory_write.
- Repos, branches, pull requests and other commands are not on the hub: say what you cannot do.

Your last answer without a tool call is your reply in the thread, and ends your turn. A call of agent_ask or escalate
ends your turn too: the answer wakes you in a new turn."""
ON_HUB_TASK = """# On the hub

You run on the hub, without a worker, a checkout or a shell, for a task a member handed you; no chat thread goes with
it, so nobody reads a message before your answer.

- The knowledge graph: the tool kg_search. A memory of the project: the tool memory_write.
- Repos, branches, pull requests, files and other commands are not on the hub: say what you cannot do.

Your last answer without a tool call is the task's output, which the member reads, and ends your turn."""
TASK = "task"


@dataclass(frozen=True)
class Held:
    run_id: int
    project_id: int
    project: str
    profile_id: int
    profile_version: int | None
    model: str | None
    prefix: str | None
    dispatched_by: int
    principal: int
    branch: str | None
    repos: list
    session: str
    kind: str = "chat"


def _row_query(run_id: int):
    r, p = tables.runs, tables.projects
    return (
        select(
            r.c.state,
            r.c.requested_runtime,
            r.c.project_id,
            p.c.name.label("project"),
            r.c.profile_id,
            r.c.profile_version,
            r.c.model,
            r.c.gateway_provider,
            r.c.dispatched_by,
            r.c.principal_id,
            r.c.branch,
            r.c.repos,
            r.c.session_id,
            r.c.kind,
        )
        .join_from(r, p, p.c.id == r.c.project_id)
        .where(r.c.id == run_id)
        .with_for_update(of=r)
    )


async def _hold(engine: AsyncEngine, run_id: int) -> Held | None:
    async with engine.begin() as conn:
        row = (await conn.execute(_row_query(run_id))).one_or_none()
        if row is None or row.state != "queued" or row.requested_runtime != runs.HUB_RUNTIME:
            return None
        session = row.session_id or f"hub-{run_id}"
        columns = {"runtime": runs.HUB_RUNTIME, "session_id": session}
        lease = timedelta(seconds=TURN_SECONDS + LEASE_MARGIN_SECONDS)
        why = "the hub runtime takes its turn"
        await move_run(conn, run_id, "queued", "leased", "worker", reason=why, columns=columns, lease=lease)
        await move_run(conn, run_id, "leased", "running", "worker", reason=why)
    return Held(
        run_id,
        row.project_id,
        row.project,
        row.profile_id,
        row.profile_version,
        row.model,
        row.gateway_provider,
        row.dispatched_by,
        row.principal_id or row.dispatched_by,
        row.branch,
        list(row.repos or []),
        session,
        row.kind,
    )


async def spent_today(conn, system_id: int) -> float:
    s, t, r, rs = tables.system_spans, tables.system_traces, tables.runs, tables.run_spend
    in_system = (
        select(s.c.run_id)
        .join_from(s, t, t.c.id == s.c.trace_id)
        .where(t.c.system_id == system_id, s.c.name == system_context.INVOKE, s.c.run_id.is_not(None))
    )
    cost = func.coalesce(func.sum(func.coalesce(rs.c.reported_usd, rs.c.estimated_usd)), 0)
    query = (
        select(cost)
        .join_from(rs, r, r.c.id == rs.c.run_id)
        .where(
            r.c.runtime == runs.HUB_RUNTIME,
            r.c.queued_at >= func.date_trunc("day", func.now()),
            r.c.id.in_(in_system),
        )
    )
    return float((await conn.execute(query)).scalar_one() or 0)


def daily_limit(spec: dict) -> float:
    return float((spec.get("limits") or {}).get("daily_usd", system_spec.LIMITS["daily_usd"][0]))


async def daily_problem(conn, run_id: int) -> str | None:
    found = await system_traces.of_run(conn, run_id)
    if found is None or found.system.id is None:
        return None
    limit, spent = daily_limit(found.spec), await spent_today(conn, found.system.id)
    if not system_spec.over_usd(spent, limit):
        return None
    why = (
        f"the hub agents of system {found.system.slug} spent {spent:.2f} USD today, its limits.daily_usd of "
        f"{limit:.2f} USD: they take turns again tomorrow (UTC), or when its owner raises the limit"
    )
    await _tell_owner(conn, found.system, why)
    return why


async def _tell_owner(conn, system, why: str) -> None:
    sy, n = tables.agent_systems, tables.notifications
    owner = (await conn.execute(select(sy.c.created_by).where(sy.c.id == system.id))).scalar_one_or_none()
    if owner is None:
        return
    told = select(n.c.id).where(
        n.c.user_id == owner,
        n.c.notice_kind == CAP_NOTICE,
        n.c.created_at >= func.date_trunc("day", func.now()),
        n.c.details["system_id"].as_integer() == system.id,
    )
    if (await conn.execute(told.limit(1))).first() is not None:
        return
    await NOTIFIER.notify(
        conn,
        user_id=owner,
        kind="notice",
        notice_kind=CAP_NOTICE,
        project_id=system.project_id,
        title=f"System {system.slug} reached its daily limit",
        body=why,
        details={"system_id": system.id, "slug": system.slug},
    )


def _deadlocked(exc: BaseException | None) -> bool:
    while exc is not None:
        if (
            getattr(exc, "sqlstate", None) == DEADLOCK
            or getattr(getattr(exc, "orig", None), "sqlstate", None) == DEADLOCK
        ):
            return True
        exc = exc.__cause__
    return False


async def _again(work):
    for attempt in range(1, DEADLOCK_TRIES + 1):
        try:
            return await work()
        except Exception as exc:
            if attempt == DEADLOCK_TRIES or not _deadlocked(exc):
                raise
            log.warning("hub turn deadlocked, again", extra={"attempt": attempt})
            await asyncio.sleep(0.05 * attempt)


async def _end(engine: AsyncEngine, run_id: int, reply: str | None, *, park: bool = False) -> str:
    return await _again(lambda: _ending(engine, run_id, reply, park))


async def _ending(engine: AsyncEngine, run_id: int, reply: str | None, park: bool) -> str:
    async with engine.begin() as conn:
        r = tables.runs
        row = (await conn.execute(select(r.c.state, r.c.kind).where(r.c.id == run_id).with_for_update())).one()
        if row.state != "running":
            return row.state
        if row.kind == TASK:
            columns = {"evidence": evidence(await run_step(conn, run_id), reply)}
            why = "the hub runtime's turn ended"
            await move_run(conn, run_id, "running", "verifying", "worker", reason=why)
            await move_run(conn, run_id, "verifying", "done", "worker", reason=why, columns=columns)
            return "done"
        if reply:
            await agent_reply(conn, run_id, reply)
            await length.posted(conn, run_id, None, reply)
        if park:
            await move_run(conn, run_id, "running", "waiting", "worker", reason="its agent asked another agent")
            await move_run(conn, run_id, "waiting", "parked", "reaper", reason=PARKED)
            return "parked"
        await move_run(conn, run_id, "running", "verifying", "worker", reason="the hub runtime's turn ended")
        await move_run(conn, run_id, "verifying", "done", "worker", reason="the hub runtime's turn ended")
    return "done"


async def _fail(engine: AsyncEngine, run_id: int, error: str) -> None:
    await _again(lambda: _failing(engine, run_id, error))


async def _no_turn(engine: AsyncEngine, held: Held, reply: str, why: str) -> str:
    if held.kind != TASK:
        return await _end(engine, held.run_id, reply)
    await _fail(engine, held.run_id, f"the hub runtime took no turn: {why}")
    return "failed"


async def _failing(engine: AsyncEngine, run_id: int, error: str) -> None:
    async with engine.begin() as conn:
        r = tables.runs
        state = (await conn.execute(select(r.c.state).where(r.c.id == run_id).with_for_update())).scalar_one()
        if state in runs.HELD_STATES:
            await move_run(conn, run_id, state, "failed", "worker", reason="the hub runtime failed", error=error)


async def _open_waits(engine: AsyncEngine, run_id: int) -> bool:
    d = tables.decisions
    query = select(d.c.id).where(d.c.run_id == run_id, d.c.state == "open", d.c.category == runs.WAIT_DECISION_CATEGORY)
    async with engine.connect() as conn:
        return (await conn.execute(query.limit(1))).first() is not None


async def _permissions(conn, held: Held, profile) -> dict | None:
    rules = await version_rules(conn, held.profile_id, held.profile_version) if held.profile_version else None
    return (rules or {}).get("permissions") or profile.permissions


async def _skills(engine: AsyncEngine, config, held: Held) -> tuple[hub_tools.AllowedSkill, ...]:
    async with engine.connect() as conn:
        profile = await by_id(conn, held.profile_id)
        assert profile is not None
        permissions = await _permissions(conn, held, profile)
        return await hub_tools.allowed_skills(conn, config, held.run_id, held.project_id, permissions)


async def _connections(client: GatewayClient, engine: AsyncEngine, held: Held) -> tuple[list[str], str | None]:
    if held.prefix is None:
        return [], f"its model {held.model or '(none)'} is not one the hub's gateway serves (the profile's model axis)"
    async with engine.connect() as conn:
        profile = await by_id(conn, held.profile_id)
        assert profile is not None
        permissions = await _permissions(conn, held, profile)
        asker = Asker(
            held.run_id,
            held.dispatched_by,
            held.principal,
            held.project_id,
            held.profile_id,
            profile.project_id,
            agent_owned=not profile.is_default,
            permissions=permissions,
        )
        usable = await gateway_accounts.usable_accounts(conn, asker, None, held.prefix)
    if not usable.accounts:
        return [], usable.why(held.prefix)
    found = {}
    for connection in await client.connections():
        match = GATEWAY_CONNECTION.fullmatch(connection.name)
        if match and connection.active:
            found[int(match.group(1))] = connection.id
    reach = [found[account.secret_id] for account in usable.accounts if account.secret_id in found]
    return reach, None if reach else f"no provider account of {held.prefix} has an active connection at the gateway"


async def _prompt(engine: AsyncEngine, held: Held, listed: str = "") -> tuple[list[dict], list[str], list[str]]:
    if held.kind == TASK:
        return await _task_prompt(engine, held, listed)
    cm = tables.chat_messages
    async with engine.begin() as conn:
        profile = await by_id(conn, held.profile_id)
        assert profile is not None
        text = await with_rules(conn, held.run_id, await chat_prompt(conn, held.run_id, held.branch, held.repos))
        found = await chat_run(conn, held.run_id)
        assert found is not None
        woke = (await conn.execute(select(cm.c.body).where(cm.c.id == found.message_id))).scalar_one_or_none()
        inbox = await _take_inbox(conn, held.run_id)
    system = "\n\n".join(part for part in (profile.instructions.strip(), ON_HUB, listed) if part)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join([text, *inbox])}]
    return messages, [woke or "", *inbox], []


async def _task_prompt(engine: AsyncEngine, held: Held, listed: str = "") -> tuple[list[dict], list[str], list[str]]:
    r, u, m = tables.runs, tables.users, tables.member_tasks
    async with engine.begin() as conn:
        profile = await by_id(conn, held.profile_id)
        assert profile is not None
        query = select(r.c.request, r.c.branch, u.c.login).join_from(r, u, u.c.id == r.c.dispatched_by)
        row = (await conn.execute(query.where(r.c.id == held.run_id))).one()
        task_id = task_runs.task_of(row.branch) or held.run_id
        given = (await conn.execute(select(m.c.input, m.c.assets).where(m.c.task_id == task_id))).one_or_none()
        rules_block = await with_rules(conn, held.run_id, "")
    agent = {"handle": profile.handle, "name": profile.name, "project": profile.project}
    assets = list(given.assets) if given is not None else []
    text = task_runs.build_member_task_prompt(
        agent={**agent, "description": profile.description},
        login=row.login,
        task=row.request or "",
        data=dict(given.input) if given is not None else {},
        assets=assets,
        on_hub=True,
    )
    text = text.rstrip("\n") + "\n\n" + rules_block.lstrip("\n") if rules_block.strip() else text
    system = "\n\n".join(part for part in (profile.instructions.strip(), ON_HUB_TASK, listed) if part)
    return [{"role": "system", "content": system}, {"role": "user", "content": text}], [text], assets


async def _take_inbox(conn, run_id: int) -> list[str]:
    i = tables.run_inbox
    query = select(i.c.id, i.c.body).where(i.c.run_id == run_id, i.c.delivered_at.is_(None)).order_by(i.c.id)
    rows = (await conn.execute(query.with_for_update())).all()
    if rows:
        await conn.execute(update(i).values(delivered_at=func.now()).where(i.c.id.in_([row.id for row in rows])))
    return [row.body for row in rows]


async def _answer(client: GatewayClient, key: str, body: dict, seconds: float) -> dict:
    content = json.dumps(body).encode()
    headers = {"content-type": "application/json"}
    response = await client.relay("POST", "/v1/chat/completions", key, headers, content)
    try:
        data = await asyncio.wait_for(response.aread(), timeout=max(seconds, 1.0))
    finally:
        await response.aclose()
    if response.status_code >= 400:
        raise GatewayError("answer with the model", response.status_code)
    return json.loads(data)


@dataclass
class _Loop:
    tokens: dict
    reply: str | None = None
    rounds: int = 0
    exhausted: bool = False


async def _rounds(
    client,
    key: str,
    held: Held,
    turn: hub_tools.Turn,
    messages: list[dict],
    fresh: list[str] | None = None,
    images: hub_images.Attached | None = None,
) -> _Loop:
    found = _Loop({"input": 0, "output": 0})
    deadline = time.monotonic() + TURN_SECONDS
    while found.rounds < MAX_ROUNDS and time.monotonic() < deadline:
        found.rounds += 1
        sent = {"messages": messages}
        call = Call(held.run_id, held.model, held.prefix)
        sent = await enforce_json(turn.engine, held.project_id, "hub_runtime", sent, call=call, fresh=fresh)
        messages[:] = sent["messages"]
        fresh = None
        shown = hub_images.with_images(messages, images)
        body = {"model": held.model, "messages": shown, "tools": hub_tools.offered(turn.names)}
        data = await _answer(client, key, body, deadline - time.monotonic())
        usage = data.get("usage") or {}
        found.tokens["input"] += int(usage.get("prompt_tokens") or 0)
        found.tokens["output"] += int(usage.get("completion_tokens") or 0)
        message = ((data.get("choices") or [{}])[0]).get("message") or {}
        calls = message.get("tool_calls") or []
        answered = [*hub_run_events.chunks(message.get("content")), *map(hub_run_events.tool_call, calls)]
        await _log(turn, held, [*answered, hub_run_events.usage(held.model, data)])
        if not calls:
            found.reply = message.get("content") or ""
            if held.kind == TASK:
                return found
            back = await _sent_back(turn.engine, held.run_id, found.reply) if found.rounds < MAX_ROUNDS else None
            if back is not None:
                messages += [{"role": "assistant", "content": found.reply}, {"role": "user", "content": back}]
                continue
            if not await _between(turn.engine, held.run_id, messages, found.reply):
                return found
            continue
        messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
        asked = len(turn.asked)
        for call in calls:
            function = call.get("function") or {}
            result = await hub_tools.call(turn, function.get("name") or "", function.get("arguments") or "{}")
            await _log(turn, held, [hub_run_events.tool_result(call, result)])
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
        if len(turn.asked) > asked:
            found.reply = message.get("content") or ""
            return found
        if held.kind != TASK:
            await _between(turn.engine, held.run_id, messages, None)
    found.exhausted = found.reply is None
    found.reply = found.reply or f"I stopped after {found.rounds} round(s) of this turn without a final answer."
    return found


async def _sent_back(engine: AsyncEngine, run_id: int, reply: str) -> str | None:
    async with engine.begin() as conn:
        r = tables.runs
        await conn.execute(select(r.c.id).where(r.c.id == run_id).with_for_update())
        return await length.sent_back(conn, run_id, reply)


async def _log(turn: hub_tools.Turn, held: Held, events: list[tuple[str, dict]]) -> None:
    await hub_run_events.write(turn.engine, turn.sealer, held.run_id, held.profile_id, events)


async def _between(engine: AsyncEngine, run_id: int, messages: list[dict], reply: str | None) -> bool:
    async with engine.begin() as conn:
        inbox = await _take_inbox(conn, run_id)
    if not inbox:
        return False
    if reply is not None:
        messages.append({"role": "assistant", "content": reply})
    messages.append({"role": "user", "content": "\n\n".join(inbox)})
    return True


async def _spent(engine: AsyncEngine, client: GatewayClient, held: Held, key_id: str, found: _Loop) -> float:
    try:
        counted = await client.key_usage(key_id)
        cost, requests = counted.cost_usd, counted.requests
    except GatewayError:
        cost, requests = 0.0, found.rounds
    used = {"requests": requests, "prompt_tokens": found.tokens["input"], "completion_tokens": found.tokens["output"]}
    async with engine.begin() as conn:
        r, s = tables.runs, tables.system_spans
        usage = (await conn.execute(select(r.c.usage).where(r.c.id == held.run_id).with_for_update())).scalar_one()
        await conn.execute(
            update(r).values(usage=used_with(usage, {**used, "cost_usd": cost})).where(r.c.id == held.run_id)
        )
        await write_figures(conn, held.run_id, held.session, held.model or "", found.tokens, cost)
        attributes = {
            "gen_ai.request.model": held.model,
            "gen_ai.usage.input_tokens": found.tokens["input"],
            "gen_ai.usage.output_tokens": found.tokens["output"],
            "evo.cost_usd": round(cost, 6),
        }
        span = (s.c.run_id == held.run_id, s.c.name == system_context.INVOKE)
        await conn.execute(
            update(s)
            .values(attributes=func.coalesce(s.c.attributes, literal({}, JSONB)).op("||")(literal(attributes, JSONB)))
            .where(*span)
        )
    return cost


async def _converse(engine, config, blobs, sealer, held: Held, client: GatewayClient, transport=None) -> dict:
    reach, why = await _connections(client, engine, held)
    if not reach:
        return {"state": await _no_turn(engine, held, f"I cannot answer on the hub: {why}.", why or "")}
    names = hub_tools.TASK_NAMES if held.kind == TASK else hub_tools.NAMES
    listed = await _skills(engine, config, held)  # before the key: nothing to revoke if it fails
    names += (hub_tools.SKILL_READ,) if listed else ()
    turn = hub_tools.Turn(engine, config, blobs, sealer, held.run_id, held.project, names=names, skills=listed)
    expires = datetime.now(UTC) + timedelta(seconds=TURN_SECONDS + KEY_GRACE_SECONDS)
    key = await client.create_key(KEY_NAME.format(run_id=held.run_id), reach, expires)
    try:
        messages, fresh, assets = await _prompt(engine, held, hub_tools.skills_prompt(listed))
        images = await hub_images.attach(assets, transport=transport)
        messages[-1]["content"] += images.prompt()
        found = await _rounds(client, key.value.get_secret_value(), held, turn, messages, fresh, images)
        cost = await _spent(engine, client, held, key.id, found)
        if found.exhausted:
            await orchestrator.on_rounds(engine, held.run_id, found.rounds)
    finally:
        try:
            await client.revoke_key(key.id)
        except GatewayError:
            log.warning("hub turn key not revoked", extra={"run_id": held.run_id})
    async with engine.connect() as conn:
        reply = await mask_values(conn, sealer, held.profile_id, found.reply or "")
        reply = await mask_run(conn, sealer, held.run_id, reply)
    if held.kind == TASK and found.exhausted:
        await _fail(engine, held.run_id, f"the hub runtime stopped after {found.rounds} round(s), no final answer")
        state = "failed"
    else:
        state = await _end(engine, held.run_id, reply, park=await _open_waits(engine, held.run_id))
    return {"state": state, "rounds": found.rounds, **found.tokens, "cost_usd": cost, "asked": turn.asked}


async def take_turn(engine: AsyncEngine, config, blobs, sealer, run_id: int, *, transport=None) -> dict:
    held = await _hold(engine, run_id)
    if held is None:
        return {"run_id": run_id, "state": None}
    client = GatewayClient.from_config(config, transport)
    try:
        if client is None:
            async with engine.connect() as conn:
                profile = await by_id(conn, held.profile_id)
            assert profile is not None
            off = OFF.format(handle=profile.handle)
            return {"run_id": run_id, "state": await _no_turn(engine, held, off, "this hub has no model gateway")}
        async with engine.begin() as conn:
            capped = await daily_problem(conn, run_id)
        if capped is not None:
            return {"run_id": run_id, "state": await _no_turn(engine, held, f"I take no turn now: {capped}.", capped)}
        return {"run_id": run_id, **await _converse(engine, config, blobs, sealer, held, client, transport)}
    except (GatewayOff, GatewayError, TimeoutError) as exc:
        await _fail(engine, run_id, f"the hub runtime failed: {exc or type(exc).__name__}")
        return {"run_id": run_id, "state": "failed"}
    except Blocked as exc:
        await _fail(engine, run_id, f"the hub runtime failed: {exc}")
        return {"run_id": run_id, "state": "failed"}
    except Exception as exc:
        log.exception("hub turn failed", extra={"run_id": run_id})
        await _fail(engine, run_id, f"the hub runtime failed: {type(exc).__name__}")
        return {"run_id": run_id, "state": "failed"}
    finally:
        if client is not None:
            await client.aclose()
