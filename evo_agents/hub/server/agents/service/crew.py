"""GET /v1/projects/{p}/runs/{id}/crew, read lazily by the run page: the run that asked a run, the runs it asked with
their outcome, its trace and the open threads of the Orchestrator about it.

It reads as the trace page does (``systems.service.views``): a run of another project shows its agent, state and
outcome, and its goal and what is left only to a member with a grant on that project, when the label of the run passes
what this project's hub sink lets in (``asks.withheld_from``). The trace and the work chat show when the caller reads
the chat the trace was opened in or the work chat.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server.agents.models.crew import CrewAsked, CrewRun, CrewThread, CrewTrace, RunCrew
from evo_agents.hub.server.agents.repository import crew as repository
from evo_agents.hub.server.agents.repository import tasking
from evo_agents.hub.server.agents.service import asks
from evo_agents.hub.server.runs.service.views import readable_run
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.systems.service import views as trace_views


async def _withheld(conn: AsyncConnection, user: Principal, row, own_project: int, granted: dict[int, bool]) -> bool:
    if row.project_id == own_project:
        return False
    if row.project_id not in granted:
        granted[row.project_id] = await tasking.project_role(conn, user.user_id, row.project_id) is not None
    if not granted[row.project_id]:
        return True
    return await asks.withheld_from(conn, row.run_id, own_project) is not None


def _run(row, withheld: bool) -> dict:
    return {
        "run_id": row.run_id,
        "project": row.project,
        "agent": row.agent,
        "goal": None if withheld else row.goal,
        "state": row.state,
        "at": row.at,
        "needs_person": row.needs_person,
        "content_withheld": withheld,
    }


async def crew(engine: AsyncEngine, user: Principal, project: str, run_id: int, sink: str | None) -> RunCrew:
    """The crew of run ``run_id`` of ``project``, for a caller who may read the run (``readable_run``)."""
    async with engine.begin() as conn:
        access = await readable_run(conn, user, project, run_id, sink)
        own = access.project_id
        granted = {own: True}
        asker = await repository.asker_of(conn, run_id)
        asker_row = None if asker is None else await repository.run_row(conn, asker)
        asked_by = None
        if asker_row is not None:
            asked_by = CrewRun(**_run(asker_row, await _withheld(conn, user, asker_row, own, granted)))
        asked = []
        for row in await repository.asked_runs(conn, run_id):
            withheld = await _withheld(conn, user, row, own, granted)
            outcome, left = await asks.handed_outcome(conn, row.run_id) if row.state == "done" else (None, None)
            asked.append(CrewAsked(**_run(row, withheld), outcome=outcome, left=None if withheld else left))
        found = await repository.trace_of(conn, run_id)
        trace = None
        if found is not None and await trace_views.readable(conn, user, found.chat_id, found.work_chat_id):
            work = found.work_chat_id
            own_work = work is not None and await trace_views.readable(conn, user, work)
            trace = CrewTrace(
                id=found.id, system=found.system_slug, project=found.project, work_chat_id=work if own_work else None
            )
        threads = [
            CrewThread(id=t.id, rule=t.rule, question=t.subject, chat_id=t.chat_id, root_id=t.root_message_id)
            for t in await repository.open_threads(conn, run_id)
            if await trace_views.readable(conn, user, t.chat_id)
        ]
    return RunCrew(asked_by=asked_by, asked=asked, trace=trace, orchestrator_threads=threads)
