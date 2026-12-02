"""What the end of a review run does with its proposals (``evo_agents.hub.server.proposals``): the notice run_failed
when it failed, and its open tier 2 proposals as Inbox items of its owner (notifications of kind proposal), the most
evidence first, as long as the day has room under the charter's ``max_decisions_per_day``: the proposals that became
Inbox items on the same local day of the charter's time zone count against it; the others stay in the list alone. A
review run that is done counts once on each playbook entry its prompt showed, and the playbook's maintenance runs
(``playbook.service.exposed``). ``runs.service.state`` calls ``review_ended`` in the transaction that ends the run.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.service.state import RunStep
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)


async def _inbox_room(conn: AsyncConnection, project_id: int, charter: dict) -> int:
    """How many more tier 2 proposals of the project may become Inbox items today, in the charter's time zone; with
    pacing, in its period (a week starts on Monday, as Postgres's date_trunc has it)."""
    p = tables.proposals
    zone = curator.zone_of(charter)
    unit = (curator.pacing_of(charter) or {}).get("period") or "day"
    today = func.date_trunc(unit, func.timezone(zone, func.now()))
    used = (
        await conn.execute(
            select(func.count()).where(
                p.c.project_id == project_id,
                p.c.inbox_at.is_not(None),
                func.date_trunc(unit, func.timezone(zone, p.c.inbox_at)) == today,
            )
        )
    ).scalar_one()
    return max(0, int(charter.get("max_decisions_per_day", 0)) - used)


async def review_ended(conn: AsyncConnection, found: RunStep, old: str, new: str, *, reason: str) -> list[int]:
    """What the end of review run ``found`` does: the notice run_failed when it failed, and its open tier 2
    proposals as Inbox items of its owner while the day has room (see the module's docstring); their ids."""
    if new not in runs.TERMINAL_STATES:
        return []
    project_id = found.project_id
    if new == "done" and project_id is not None:
        # it reads the runs of the routes that import this module
        from evo_agents.hub.server.playbook import service as playbook

        await playbook.exposed(conn, found.run_id, project_id)
    if new == "failed":
        error = found.error or reason
        await NOTIFIER.notify(
            conn,
            user_id=found.dispatcher_id,
            kind="notice",
            notice_kind="run_failed",
            project_id=project_id,
            run_id=found.run_id,
            title=f"Review run #{found.run_id} of {found.project} failed",
            body=error,
            details={"run_kind": "review", "error": error},
            link=NOTIFIER.run_link(found.project, found.run_id),
        )
    c, p = tables.charters, tables.proposals
    charter = (
        await conn.execute(select(c.c.body).where(c.c.project_id == project_id).order_by(c.c.revision.desc()).limit(1))
    ).scalar_one_or_none()
    if charter is None:
        return []
    room = await _inbox_room(conn, project_id, charter)
    if room <= 0:
        return []
    waiting = (
        await conn.execute(
            select(p.c.id, p.c.title, p.c.kind, p.c.lens, p.c.summary, p.c.evidence_count)
            .where(p.c.run_id == found.run_id, p.c.tier == 2, p.c.state == "open", p.c.inbox_at.is_(None))
            .order_by(p.c.evidence_count.desc(), p.c.id)
            .limit(room)
        )
    ).all()
    for row in waiting:
        await conn.execute(update(p).values(inbox_at=func.now()).where(p.c.id == row.id))
        await NOTIFIER.notify(
            conn,
            user_id=found.dispatcher_id,
            kind="proposal",
            project_id=project_id,
            run_id=found.run_id,
            proposal_id=row.id,
            title=f"Proposal #{row.id} (tier 2): {row.title}",
            body=row.summary,
            details={"tier": 2, "kind": row.kind, "lens": row.lens, "evidence": row.evidence_count},
            link=proposal_link(row.id),
        )
    if waiting:
        log.info("proposals in the inbox", extra={"run_id": found.run_id, "proposals": [row.id for row in waiting]})
    return [row.id for row in waiting]


def proposal_link(proposal_id: int) -> str:
    """Where the web shows a proposal and its answer buttons."""
    return f"/inbox?proposal={proposal_id}"
