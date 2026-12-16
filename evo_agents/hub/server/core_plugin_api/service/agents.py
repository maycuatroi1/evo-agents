"""The plugin's agent types and chat runs (API 1.3): an agent type a project enabled, a task handed to it (on a branch
it names and with the agent time it asks for, 1.4; on nodes with the labels it asks for, 1.13), and a reply in the
thread a chat run answers in. Private to ``core_plugin_api``."""

from __future__ import annotations

import re
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import enabled_in
from evo_agents.hub.server.agents.service import agent_types
from evo_agents.hub.server.chats.service.runs import hub_reply
from evo_agents.hub.server.core_plugin_api.models.types import AgentTypeRef, ChatRunRef, Plugin, TaskHanded
from evo_agents.hub.server.core_plugin_api.service.handles import own_plugin
from evo_agents.hub.server.core_plugin_api.service.reads import enabled_project
from evo_agents.hub.server.runs.service import task_dispatch
from evo_agents.hub.server.workers.models.workers import LABEL, MAX_LABELS
from evo_agents.hub.tasks import runs as task_runs

MAX_REPLY_CHARS = 16_000
MAX_TASK_MINUTES = task_runs.MAX_MINUTES


def _labels(worker_labels: Sequence[str] | None) -> tuple[str, ...]:
    if worker_labels is None:
        return ()
    if isinstance(worker_labels, str) or not isinstance(worker_labels, Sequence):
        raise ValueError("worker_labels is a list of labels")
    if len(worker_labels) > MAX_LABELS:
        raise ValueError(f"a task asks for at most {MAX_LABELS} worker labels")
    for value in worker_labels:
        if not isinstance(value, str) or not re.fullmatch(LABEL, value):
            raise ValueError(f"worker label {value!r} is not a label a worker carries ({LABEL})")
    return tuple(worker_labels)


async def enabled_agent_type(conn: AsyncConnection, plugin: Plugin, project: str, name: str) -> AgentTypeRef | None:
    """The plugin's agent type ``name`` as ``project`` enabled it, or None when the project never did."""
    project_id = await enabled_project(conn, plugin, project)
    enabled = await enabled_in(conn, plugin.id, project_id)
    row = await agent_types.enabled_type(conn, project_id, enabled.id, name)  # pyright: ignore[reportOptionalMemberAccess]
    if row is None:
        return None
    on = row.disabled_at is None and row.profile_deleted_at is None
    return AgentTypeRef(name, row.handle, row.profile_id, on)


async def hand_task(
    conn: AsyncConnection,
    plugin: Plugin,
    project: str,
    agent_type: str,
    task: str,
    *,
    title: str | None = None,
    for_user: int | None = None,
    repo: str | None = None,
    branch: str | None = None,
    minutes: int | None = None,
    worker_labels: Sequence[str] | None = None,
) -> TaskHanded:
    """Hand ``task`` to the plugin's agent type ``agent_type`` in ``project``, as the hub's task route does but for
    the token and the grant: a task run queued in the caller's transaction, for member ``for_user`` when given (the
    run is bounded by theirs and the type's run_as), or why none was. (1.4) ``repo`` and ``branch`` name a branch of
    one repo of the project that is no default branch, such as ``post/<slug>``: the run checks it out and pushes back
    to it, never forced, the other repos staying on ``task/<run>``; ``minutes``, its agent time, at most
    ``MAX_TASK_MINUTES``, within the type's daily cap. (1.13) ``worker_labels``, labels a worker carries: the run waits
    for a node of the agent type's pool that carries every one of them, as a plan's ``worker_labels`` asks."""
    project_id = await enabled_project(conn, plugin, project)
    if not isinstance(task, str) or not task.strip():
        raise ValueError("a task is a text that is not empty")
    if (repo is None) != (branch is None):
        raise ValueError("a task names a repo and its branch together, or neither")
    if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int)):
        raise ValueError("minutes is a whole number")
    labels = _labels(worker_labels)
    run_id, refused = await task_dispatch.hand_own_task(
        conn,
        plugin.id,
        project_id,
        agent_type,
        task,
        title=title,
        for_id=for_user,
        repo=repo,
        branch=branch,
        minutes=minutes,
        worker_labels=labels,
    )
    return TaskHanded(run_id, refused)


async def reply_in_chat(conn: AsyncConnection, plugin: Plugin, run: ChatRunRef, text: str) -> int:
    """A message of the hub in the thread chat run ``run`` (from ``chat_run_of``) answers in, such as what a tool did
    outside the run; its id. ``text`` is cut to MAX_REPLY_CHARS."""
    own_plugin(plugin)
    if not isinstance(run, ChatRunRef):
        raise ValueError("a chat run comes from chat_run_of")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a reply is a text that is not empty")
    return await hub_reply(conn, run.chat_id, run.root_id, text[:MAX_REPLY_CHARS])
