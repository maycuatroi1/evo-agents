"""The ACP events a turn of the hub runtime writes to its run's log."""

from __future__ import annotations

import json
import logging

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agent_accounts.service.mask import masked, profile_values, run_values
from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.runs.service.state import notify_events
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

MESSAGE_PART = 16 * 1024
FAILED_PREFIXES = ("error:", "refused:")


def message_parts(text: str, size: int = MESSAGE_PART) -> list[str]:
    parts = []
    while len(text) > size:
        cut = -1
        for mark in ("\n\n", "\n"):
            found = text.rfind(mark, size // 2, size)
            if found >= 0:
                cut = found + len(mark)
                break
        cut = cut if cut > 0 else size
        parts.append(text[:cut])
        text = text[cut:]
    if text:
        parts.append(text)
    return parts


def chunks(text: str | None) -> list[tuple[str, dict]]:
    return [("agent_message_chunk", {"content": {"type": "text", "text": part}}) for part in message_parts(text or "")]


def tool_call(call: dict) -> tuple[str, dict]:
    function = call.get("function") or {}
    raw = function.get("arguments") or "{}"
    try:
        arguments = json.loads(raw)
    except json.JSONDecodeError:
        arguments = raw
    body = {
        "toolCallId": call.get("id") or "",
        "title": function.get("name") or "",
        "kind": "other",
        "status": "in_progress",
        "rawInput": arguments,
    }
    return "tool_call", body


def tool_result(call: dict, result: str) -> tuple[str, dict]:
    status = "failed" if result.startswith(FAILED_PREFIXES) else "completed"
    content = [{"type": "content", "content": {"type": "text", "text": result}}]
    return "tool_call_update", {"toolCallId": call.get("id") or "", "status": status, "content": content}


def usage(model: str | None, data: dict) -> tuple[str, dict]:
    used = data.get("usage") or {}
    tokens = {
        "input_tokens": int(used.get("prompt_tokens") or 0),
        "output_tokens": int(used.get("completion_tokens") or 0),
    }
    return "usage_update", {"usage": tokens, "model": model}


async def write(
    engine: AsyncEngine, sealer: Sealer | None, run_id: int, profile_id: int, events: list[tuple[str, dict]]
) -> int:
    if not events:
        return 0
    try:
        return await _write(engine, sealer, run_id, profile_id, events)
    except Exception:
        log.exception("hub turn events not written", extra={"run_id": run_id})
        return 0


async def _write(
    engine: AsyncEngine, sealer: Sealer | None, run_id: int, profile_id: int, events: list[tuple[str, dict]]
) -> int:
    r, e = tables.runs, tables.run_events
    async with engine.begin() as conn:
        last = (await conn.execute(select(r.c.event_seq).where(r.c.id == run_id).with_for_update())).scalar_one()
        events = runs.fitting_events(events, lambda event: event[0], last)
        if not events:
            return 0
        values = sorted(
            set(await profile_values(conn, sealer, profile_id)) | set(await run_values(conn, sealer, run_id)),
            key=len,
            reverse=True,
        )
        rows = []
        for seq, (kind, body) in enumerate(events, start=last + 1):
            stored, cut = runs.fit_event_body(runs.without_nul(masked(body, values)))  # pyright: ignore[reportArgumentType]
            rows.append({"run_id": run_id, "seq": seq, "kind": kind, "body": stored, "truncated": cut})
        await conn.execute(insert(e), rows)
        await conn.execute(update(r).values(event_seq=r.c.event_seq + len(rows)).where(r.c.id == run_id))
        await notify_events(conn, run_id)
    return len(rows)
