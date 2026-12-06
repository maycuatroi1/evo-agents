"""The row of the next attempt of a run the hub lost: what a retry copies from the run it goes on from."""

from __future__ import annotations

from sqlalchemy import insert, select

from evo_agents.hub.tables import core as tables

CHAT_COLUMNS = ("chat_id", "chat_message_id", "hop")  # a chat run's retry keeps them; NULL for any other kind
CHAT_COLUMNS += ("spawned_by_run_id", "spawned_wait_id")  # a run another agent asked: the attempt that ends answers it


def next_attempt(run_id: int):
    r = tables.runs
    copied = (
        "kind",
        "project_id",
        "plan_id",
        "step_key",
        "title",
        "plan_revision",
        "dispatched_by",
        "dispatched_via",
        "pinned_worker_id",
        "requested_runtime",
        "mode",
        "approval",
        "timeout_s",
        "max_attempts",
        "repo",
        "branch",
        "repos",
        "session_per_step",
        "model",
        "gateway_provider",
        "schedule_id",
        "schedule_night",
        "budget",
        "request",
        "profile_id",
        "profile_version",
        "plugin_config",
        "agent_type_id",
        "pulls",
        "browser",
        "browser_identities",
        "selector",
        "tolerations",
        "principal_id",
        "autonomy",
        "as_owner",
        "as_owner_since",
        *CHAT_COLUMNS,
    )
    source = select(
        *(r.c[name] for name in copied),
        r.c.requested_runtime.label("runtime"),
        (r.c.attempt + 1).label("attempt"),
        r.c.id.label("parent_run_id"),
    ).where(r.c.id == run_id)
    return insert(r).from_select([*copied, "runtime", "attempt", "parent_run_id"], source).returning(r.c.id)
