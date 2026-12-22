"""Whether the hub's GitHub App covers each repo of a project for the caller: the lease's own ``GitHubApp.tokens``,
each token it makes revoked at once, so nothing is leased, recorded or audited."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.server.credentials.models.leases import NO_APP
from evo_agents.hub.server.credentials.models.repo_access import RepoAccess, RepoAccessCheck
from evo_agents.hub.server.credentials.repository import access_check as repository
from evo_agents.hub.server.forge.client.github_app import (
    AppTokens,
    GitHubApp,
    Pusher,
    no_longer_installed,
    not_installed,
)
from evo_agents.hub.server.project_registry.service.projects import project_view
from evo_agents.hub.server.security import Principal

NO_ORIGIN = "the project lists no origin for it"
NOT_GITHUB = "its origin is not on GitHub, so the GitHub App plays no part: a run needs a git secret for it"


async def repo_access(engine: AsyncEngine, app: GitHubApp | None, missing_app: str, user: Principal, project: str):
    async with engine.connect() as conn:
        found = await project_view(conn, user, project)
        github_id = await repository.github_id(conn, user.user_id)
    places = {repo.name: (repo.origin, github_repo(repo.origin) if repo.origin else None) for repo in found.repos}
    wanted = [where for _, where in places.values() if where is not None]
    answer = None
    if app is not None and wanted:
        answer = await app.tokens(wanted, Pusher(user.login, github_id))
        for token in answer.tokens:
            await app.revoke_quietly(token)
    repos = [
        _state(name, origin, where, answer, NO_APP.format(missing=missing_app))
        for name, (origin, where) in places.items()
    ]
    return RepoAccessCheck(project=found.name, login=user.login, repos=repos)


def _state(
    name: str, origin: str | None, where: tuple[str, str] | None, answer: AppTokens | None, no_app: str
) -> RepoAccess:
    if where is None:
        reason = NOT_GITHUB if origin else NO_ORIGIN
        return RepoAccess(repo=name, origin=origin, github=None, state="not_github", reason=reason)
    owner, repo = where
    full = f"{owner}/{repo}"
    if answer is None:
        return RepoAccess(repo=name, origin=origin, github=full, state="no_app", reason=no_app)
    key = full.lower()
    reason = next((why for repo, why in answer.missing.items() if repo.lower() == key), None)
    if reason is None:
        state = "covered"
    elif key in {repo.lower() for repo in answer.unanswered}:
        state = "unknown"
    elif reason.lower() in (not_installed(owner, repo).lower(), no_longer_installed(owner).lower()):
        state = "missing"
    else:
        state = "permission"
    return RepoAccess(repo=name, origin=origin, github=full, state=state, reason=reason)
