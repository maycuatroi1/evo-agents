"""The waits of a chat thread, as the card pinned at its head shows them: open, or settled and how."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.waits import ThreadWait, ThreadWaits
from evo_agents.hub.server.chats.repository import waits as store
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.progress import readable_projects
from evo_agents.hub.server.runs.models.run_waits import STOP
from evo_agents.hub.server.runs.repository import run_waits as events
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.waiting_on import workflow_runs

GITHUB = "https://github.com"
KINDS = {
    hub_events.WORKFLOW_RUN: "workflow_run",
    hub_events.PULL_REQUEST: "pull_request",
    hub_events.PLAN_STEP: "plan_step",
    hub_events.TASK_STATUS: "task",
    runs.NETWORK_WAIT: "network",
}
DONE_JOB = "completed"


def _kind(wake_on: dict | None) -> str:
    if not wake_on:
        return "time"
    return KINDS.get(wake_on.get("kind"), "event")


def _failed(kind: str, payload: dict) -> bool:
    if kind == "workflow_run":
        return payload.get("failed") is True
    if kind == "pull_request":
        return payload.get("moment") == "conflicted" or (
            payload.get("moment") == "ci_finished" and payload.get("ci") == "failure"
        )
    return False


async def _settled(conn: AsyncConnection, row, kind: str) -> tuple[str, str | None]:
    if row.answered_by is not None:
        return ("stopped" if row.answer_option == STOP else "done"), None
    if not row.wake_on or kind == "network":
        return "done", None
    event = await events.event_for(conn, row.wake_on.get("project_id", row.project_id), row.wake_on)
    if event is None:
        return "expired", None
    url = event.payload.get("url")
    return ("failed" if _failed(kind, event.payload) else "done"), url if isinstance(url, str) else None


def _links(kind: str, contains: dict) -> dict:
    repo = contains.get("repo")
    if kind not in ("workflow_run", "pull_request") or not isinstance(repo, str):
        return {}
    if kind == "pull_request":
        number = contains.get("number")
        if type(number) is not int:
            return {"repo": repo}
        return {"repo": repo, "number": number, "url": f"{GITHUB}/{repo}/pull/{number}"}
    run_id = contains.get("run_id")
    if type(run_id) is not int:
        return {"repo": repo}
    return {"repo": repo, "run_number": run_id, "url": f"{GITHUB}/{repo}/actions/runs/{run_id}"}


def _jobs(read) -> dict:
    if read is None or read.jobs_total is None:
        return {}
    return {"jobs_done": sum(1 for job in read.jobs if job.status == DONE_JOB), "jobs_total": read.jobs_total}


async def thread_waits(engine: AsyncEngine, user: Principal, chat_id: int, root_id: int) -> ThreadWaits:
    async with UnitOfWork(engine) as conn:
        await chat_access(conn, user, chat_id)
        rows = await store.thread_waits(conn, chat_id, root_id)
        readable = await readable_projects(conn, user, {row.project for row in rows})
        rows = [row for row in rows if row.project in readable]
        flows = {
            row.id: (row.project_id, (row.wake_on or {}).get("contains") or {})
            for row in rows
            if _kind(row.wake_on) == "workflow_run"
        }
        reads = await workflow_runs(conn, flows) if flows else {}
        found = []
        for row in rows:
            kind = _kind(row.wake_on)
            contains = (row.wake_on or {}).get("contains") or {}
            link = _links(kind, contains)
            if row.state == "open":
                state = "waiting"
            else:
                state, url = await _settled(conn, row, kind)
                link["url"] = link.get("url") or url
            found.append(
                ThreadWait(
                    decision_id=row.id,
                    run_id=row.run_id,
                    project=row.project,
                    reason=row.question,
                    kind=kind,
                    state=state,
                    started_at=row.asked_at,
                    until=row.wake_at,
                    ended_at=row.answered_at,
                    **link,
                    **_jobs(reads.get(row.id)),
                )
            )
        return ThreadWaits(waits=found)
