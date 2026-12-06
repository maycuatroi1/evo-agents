"""Whether a run of an agent can be dispatched for want of an account pool (``pools``): a run of an agent in pool mode
is leased the env accounts of its pool alone (``credentials.survey_run``; ``repository.pool_runs``)."""

from __future__ import annotations

from evo_agents.hub.server.accounts.models.pools import NEEDS_POOL


def needs_pool(profile, project: str) -> str | None:
    if profile.account_pool_id is not None:
        return None
    return NEEDS_POOL.format(handle=profile.handle, project=project)


def chat_needs_pool(profile, project: str) -> str | None:
    if profile.runs_on == "hub":
        return None
    return needs_pool(profile, project)
