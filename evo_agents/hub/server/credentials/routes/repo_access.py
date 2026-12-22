"""The route of a repo access check, GET /v1/projects/{project}/repo-access (``service.repo_access``)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.credentials.models.repo_access import RepoAccessCheck
from evo_agents.hub.server.credentials.service.repo_access import repo_access
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["projects"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/repo-access", response_model=RepoAccessCheck, responses={404: {"model": ErrorBody}})
async def check_repo_access(project: ProjectName, request: Request, user: CurrentUser, response: Response):
    """Whether the hub's GitHub App would give a run of yours a token for each repo of the project, as a run's
    lease asks GitHub: the App installed on the repo with the permissions a run needs, and you able to push there.
    GitHub not answering reads as unknown, never as missing. It needs only to see the project, and it leases,
    records and audits nothing: each token GitHub makes for the check is revoked at once."""
    state = request.app.state
    missing_app = ", ".join(state.config.github_app_missing())
    found = await repo_access(state.engine, state.github_app, missing_app, user, project)
    response.headers.update(NO_STORE)
    return found
