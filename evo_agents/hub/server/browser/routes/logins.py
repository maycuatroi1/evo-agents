"""Logging a browser identity in, from its page or from a login decision, switching it off and on, and editing its
domains."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.browser.models.identities import REFUSALS, BrowserIdentity, DomainsEdit, IdentityId
from evo_agents.hub.server.browser.models.logins import BrowserLogin
from evo_agents.hub.server.browser.service import logins as service
from evo_agents.hub.server.decisions.models import DecisionId
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["browser"], responses={401: {"model": ErrorBody}})


@router.post(
    "/{project}/browser-identities/{identity_id}/login", status_code=201, response_model=Run, responses=REFUSALS
)
async def login_browser_identity(
    request: Request, project: ProjectName, identity_id: IdentityId, body: BrowserLogin, user: CurrentUser
) -> Run:
    """Queue a login session of an identity: Chromium on its profile, on its worker, for at most 30 minutes, which you
    open in the live view in human mode and end with Save (the profile is sealed, its version raised) or by cancelling
    it (nothing is saved). With ``worker`` it is a Move: the session runs there and the identity moves after Save.
    409 while another run holds the identity or a session of it waits, and for a disabled one."""
    return await service.queue_login(request.app.state.engine, user, project, identity_id, body)


@router.post(
    "/{project}/decisions/{decision_id}/browser-login", status_code=201, response_model=Run, responses=REFUSALS
)
async def sign_in_from_decision(
    request: Request, project: ProjectName, decision_id: DecisionId, user: CurrentUser
) -> Run:
    """Sign in from an open login decision: queue a login session of its identity on the identity's worker, opening the
    page its run asked for, or return the session it opened already. A waiting run is parked so the session takes the
    identity; Save keeps the page's host among the identity's domains, raises its version and answers the decision
    Done as you, which resumes the run. Only who may answer the decision calls it; 409 for a closed decision."""
    return await service.sign_in(request.app.state.engine, user, project, decision_id)


@router.post("/{project}/browser-identities/{identity_id}/disable", response_model=BrowserIdentity, responses=REFUSALS)
async def disable_browser_identity(
    request: Request, project: ProjectName, identity_id: IdentityId, user: CurrentUser
) -> BrowserIdentity:
    """Disable an identity: no run attaches it and its login session is refused until it is enabled; its profile is
    kept. Its member, or an admin for the project's; 409 while a run holds it."""
    return await service.set_status(request.app.state.engine, user, project, identity_id, disable=True)


@router.post("/{project}/browser-identities/{identity_id}/enable", response_model=BrowserIdentity, responses=REFUSALS)
async def enable_browser_identity(
    request: Request, project: ProjectName, identity_id: IdentityId, user: CurrentUser
) -> BrowserIdentity:
    """Enable a disabled identity: active when it has a saved profile, else needs_login."""
    return await service.set_status(request.app.state.engine, user, project, identity_id, disable=False)


@router.patch("/{project}/browser-identities/{identity_id}/domains", response_model=BrowserIdentity, responses=REFUSALS)
async def edit_browser_identity_domains(
    request: Request, project: ProjectName, identity_id: IdentityId, body: DomainsEdit, user: CurrentUser
) -> BrowserIdentity:
    """Add and remove the hosts whose cookies an identity keeps: its member, or an admin for the project's. Hosts are
    folded to lower case and checked as on creation; 422 for a host it does not keep, an edit that leaves no domain,
    or more than 50. The cookies already saved stay until its next save."""
    return await service.edit_domains(request.app.state.engine, user, project, identity_id, body)
