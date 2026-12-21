"""What logging a browser identity in allows: a login session queued on its worker (or, for a Move, on another) or from
a login decision (``sign_in``, answered Done at its save by ``signed_in``), an identity switched off and on, and its
owner told it waits for a new login (``notify_needs_login``)."""

from __future__ import annotations

import logging

import psycopg
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.browser import login as browser_login
from evo_agents.hub.credentials.core import dispatch_credential
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.browser.models.identities import MAX_DOMAINS, BrowserIdentity, DomainsEdit
from evo_agents.hub.server.browser.models.leases import Found
from evo_agents.hub.server.browser.models.logins import BrowserLogin
from evo_agents.hub.server.browser.repository import identities as identities_repository
from evo_agents.hub.server.browser.repository import logins as repository
from evo_agents.hub.server.browser.repository.profiles import locked
from evo_agents.hub.server.browser.service.identities import (
    identity_can_manage,
    identity_record,
    identity_worker,
    shown,
)
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.runs.service import dispatch
from evo_agents.hub.server.runs.service.controls import web_only_steering
from evo_agents.hub.server.runs.service.state import move_run, notify_queued, write_event
from evo_agents.hub.server.runs.service.views import run_view
from evo_agents.hub.server.security import MACHINE, Principal

log = logging.getLogger(__name__)


async def _visible(conn: AsyncConnection, user: Principal, access: ProjectAccess, identity_id: int):
    row = await locked(conn, identity_id)
    if (
        row is None
        or row.project_id != access.project_id
        or row.deleted_at is not None
        or (row.owner_kind == "member" and row.owner_id != user.user_id)
    ):
        raise NotFound(f"project {access.name} has no browser identity {identity_id} of yours or its own")
    return row


def _manager(row, user: Principal, access: ProjectAccess, what: str) -> None:
    if not identity_can_manage(row, user, access):
        held = access.role or "no grant"
        raise Forbidden(
            f"{what} a browser identity of project {access.name} needs the admin role on it; you hold {held}"
        )


async def _loggable(conn: AsyncConnection, user: Principal, access: ProjectAccess, identity_id: int, move: bool):
    row = await _visible(conn, user, access, identity_id)
    if move or row.owner_kind == "agent":
        _manager(row, user, access, "moving" if move else "logging in")
    if row.status == "disabled":
        raise Conflict(f"browser identity {row.name} is disabled: enable it before it is logged in")
    if row.held_by_run is not None:
        raise Conflict(f"run {row.held_by_run} holds the browser identity; log in after the run ends")
    waiting = await repository.open_session(conn, identity_id)
    if waiting is not None:
        raise Conflict(f"login session {waiting} of this browser identity has not ended")
    return row


async def _pinned(conn: AsyncConnection, user: Principal, access: ProjectAccess, row, worker_id: int, project: str):
    pinned = await dispatch.pinnable(conn, user, access, worker_id)
    home = await (
        agent_placement.home_of(conn, row.profile_id)
        if row.owner_kind == "agent"
        else agent_placement.default_home(conn, access.project_id)
    )
    if home is not None and pinned.pool != home.pool:
        raise Conflict(
            f"the agent whose runs these are runs in pool mode, on the nodes of pool {home.pool}, and worker "
            f"{pinned.name} is not one: move the browser identity to a node of the pool (worker); nothing was "
            "dispatched",
        )
    problems = dispatch.unfit(pinned, project, browser_login.KIND, [], "any", browser=True)
    if problems:
        raise Conflict(
            f"worker {pinned.name} cannot take this login session: {'; '.join(problems)}; nothing was dispatched",
        )
    return pinned, home


async def _queue(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, project: str, row, worker_id: int, move: bool
):
    pinned, home = await _pinned(conn, user, access, row, worker_id, project)
    title = browser_login.title_of(row.name, move=move and worker_id != row.worker_id, worker=pinned.name)
    values = {
        "kind": browser_login.KIND,
        "project_id": access.project_id,
        "title": title,
        "dispatched_by": user.user_id,
        "dispatched_via": dispatch_credential(user.kind),
        "pinned_worker_id": pinned.id,
        **(
            {
                "profile_id": row.profile_id,
                "profile_version": await repository.profile_version(conn, row.profile_id),
            }
            if home is not None and row.owner_kind == "agent"
            else {}
        ),
        "requested_runtime": "any",
        "runtime": "any",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": browser_login.TIMEOUT_MINUTES * 60,
        "max_attempts": browser_login.MAX_ATTEMPTS,
        "browser": True,
        "browser_identities": [row.id],
    }
    try:
        run_id = await dispatch.insert_run(conn, values)
    except IntegrityError as exc:
        if isinstance(exc.orig, psycopg.errors.CheckViolation):
            raise Unprocessable("the login session could not be queued; nothing was dispatched") from None
        raise
    await notify_queued(conn, run_id)
    log.info(
        "browser login session queued",
        extra={"project": project, "browser_identity": row.id, "run_id": run_id, "worker_id": pinned.id},
    )
    return run_id


async def queue_login(engine: AsyncEngine, user: Principal, project: str, identity_id: int, body: BrowserLogin) -> Run:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        dispatch.check_dispatcher(access)
        await dispatch.check_seat(conn, user)
        move = body.worker is not None
        row = await _loggable(conn, user, access, identity_id, move)
        worker_id = await identity_worker(conn, user, access, body.worker) if body.worker is not None else row.worker_id
        run_id = await _queue(conn, user, access, project, row, worker_id, move)
        target = f"{project} browser-identity:{identity_id} run:{run_id}"
        await Auditor.of(conn, user, access).record(audit.BROWSER_IDENTITY_LOGIN, target)
        return await run_view(conn, run_id)


async def _signable(conn: AsyncConnection, user: Principal, access: ProjectAccess, decision_id: int, asked):
    if asked.category != browser_login.CATEGORY:
        raise Unprocessable(f"decision {decision_id} is not a login: no login session opens from it")
    if asked.state != "open":
        raise Conflict(f"decision {decision_id} is {asked.state}, not open: sign in on the Browser page instead")
    if asked.login_identity_id is None or asked.login_url is None:
        raise Conflict(
            f"decision {decision_id} names no browser identity and page any more: sign in on the Browser page of "
            f"project {access.name}, then answer Done"
        )
    row = await identities_repository.row(conn, asked.login_identity_id, lock=True)
    if row is None or row.deleted_at is not None or row.project_id != access.project_id:
        raise NotFound(f"the browser identity of decision {decision_id} was deleted")
    if row.owner_kind == "member" and row.owner_id != user.user_id:
        raise Forbidden(f"browser identity {row.name} is another member's: only they sign it in")
    if row.status == "disabled":
        raise Conflict(f"browser identity {row.name} is disabled: enable it before it is logged in")
    return row


async def sign_in(engine: AsyncEngine, user: Principal, project: str, decision_id: int) -> Run:
    from evo_agents.hub.server.decisions.service import resume
    from evo_agents.hub.server.decisions.service.answers import asked_of

    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        plan_id, _, _ = await asked_of(conn, user, access, decision_id)
        dispatch.check_dispatcher(access)
        await dispatch.check_seat(conn, user)
        run_id, run_state, _ = await resume.lock_run_of(conn, access.project_id, plan_id, decision_id)
        asked = await repository.login_decision(conn, decision_id)
        row = await _signable(conn, user, access, decision_id, asked)
        if asked.login_run_id is not None:
            state = await repository.run_state(conn, asked.login_run_id)
            if state is not None and state not in runs.TERMINAL_STATES:
                return await run_view(conn, asked.login_run_id)
        await web_only_steering(
            conn, user, run_id, "open a login session for its decision", "sign in on the web", "queued"
        )
        if row.held_by_run is not None and row.held_by_run != run_id:
            raise Conflict(f"run {row.held_by_run} holds browser identity {row.name}; sign in after the run ends")
        waiting = await repository.open_session(conn, row.id)
        if waiting is not None:
            raise Conflict(f"login session {waiting} of browser identity {row.name} has not ended")
        if run_state == "waiting":
            why = f"{user.login} signs in to browser identity {row.name} for decision #{decision_id} in a login session"
            await move_run(conn, run_id, "waiting", "parked", "reaper", reason=why, token_id=user.token_id)
        elif run_state != "parked":
            raise Conflict(f"run {run_id} is {run_state}: a login session opens for a run that waits or is parked")
        session_id = await _queue(conn, user, access, project, row, row.worker_id, False)
        await repository.set_login_run(conn, decision_id, session_id)
        target = f"{project} browser-identity:{row.id} run:{session_id} decision:{decision_id}"
        await Auditor.of(conn, user, access).record(audit.BROWSER_IDENTITY_LOGIN, target)
        return await run_view(conn, session_id)


async def _add_host(conn: AsyncConnection, user: Principal, found: Found, url: str) -> None:
    row = await identities_repository.row(conn, found.identity.id, lock=True)
    held = list(row.domains)
    if browser_login.holds_host(held, url):
        return
    host = browser_login.host_of(url)
    if len(held) >= MAX_DOMAINS:
        log.warning("login host not kept", extra={"browser_identity": row.id, "run_id": found.run_id})
        return
    await identities_repository.set_domains(conn, row.id, [*held, host])
    target = f"{found.project} browser-identity:{row.id} run:{found.run_id} added={host}"
    await audit.record(
        conn,
        actor_id=found.dispatched_by,
        token_id=user.token_id,
        action=audit.BROWSER_IDENTITY_EDIT,
        target=target,
        project_id=found.project_id,
    )


async def signed_in(engine: AsyncEngine, user: Principal, found: Found, version: int) -> None:
    from evo_agents.hub.server.decisions.service.answers import answer_signed_in

    async with UnitOfWork(engine) as conn:
        asked = await repository.decision_of_session(conn, found.run_id)
        if asked is None or asked.login_url is None:
            return
        await _add_host(conn, user, found, asked.login_url)
        if asked.state != "open":
            return
        login = await repository.login_of(conn, found.dispatched_by)
        person = Principal(found.dispatched_by, login, False, user.token_id, MACHINE, "")
        words = (
            f"{login} signed in to browser identity {found.identity.name} in login session #{found.run_id}; its "
            f"profile is saved as version {version}, and the run's browser opens it."
        )
        try:
            async with conn.begin_nested():
                access = await project_access(conn, person, found.project)
                await answer_signed_in(conn, person, access, asked.id, browser_login.LOGIN_DONE, words)
        except HTTPException as exc:
            log.warning(
                "login decision not answered at save",
                extra={"run_id": found.run_id, "decision_id": asked.id, "error": str(exc.detail)},
            )
            said = f"The profile is saved, but decision #{asked.id} was not answered: {exc.detail}"
            await write_event(conn, found.run_id, {"text": said})


async def set_status(
    engine: AsyncEngine, user: Principal, project: str, identity_id: int, *, disable: bool
) -> BrowserIdentity:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        row = await _visible(conn, user, access, identity_id)
        _manager(row, user, access, "disabling" if disable else "enabling")
        if disable:
            if row.held_by_run is not None:
                raise Conflict(f"run {row.held_by_run} holds the browser identity; disable it after the run")
            status = "disabled"
        else:
            if row.status != "disabled":
                raise Conflict(f"browser identity {row.name} is not disabled")
            status = "active" if row.sha256 is not None else "needs_login"
        await identities_repository.set_status(conn, identity_id, status)
        action = audit.BROWSER_IDENTITY_DISABLE if disable else audit.BROWSER_IDENTITY_ENABLE
        await identity_record(conn, user, access, action, identity_id)
        return await shown(conn, user, access, project, identity_id)


async def edit_domains(
    engine: AsyncEngine, user: Principal, project: str, identity_id: int, body: DomainsEdit
) -> BrowserIdentity:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        row = await _visible(conn, user, access, identity_id)
        _manager(row, user, access, "editing the domains of")
        held = list(row.domains)
        if not body.add and not body.remove:
            raise Unprocessable("name a host to add or remove")
        absent = [host for host in dict.fromkeys(body.remove) if host not in held]
        if absent:
            raise Unprocessable(f"browser identity {row.name} does not keep {', '.join(absent)}")
        kept = [host for host in held if host not in body.remove]
        domains = kept + [host for host in dict.fromkeys(body.add) if host not in kept]
        if not domains:
            raise Unprocessable(f"browser identity {row.name} must keep at least one domain")
        if len(domains) > MAX_DOMAINS:
            raise Unprocessable(
                f"a browser identity keeps at most {MAX_DOMAINS} domains; this edit leaves {len(domains)}"
            )
        await identities_repository.set_domains(conn, identity_id, domains)
        await identity_record(conn, user, access, audit.BROWSER_IDENTITY_EDIT, identity_id)
        return await shown(conn, user, access, project, identity_id)


async def notify_needs_login(conn: AsyncConnection, identity, project: str) -> None:
    user_id = identity.owner_id or identity.created_by
    if user_id is None:
        return
    await NOTIFIER.notify(
        conn,
        user_id=user_id,
        kind="notice",
        notice_kind=browser_login.NEEDS_LOGIN_NOTICE,
        title=browser_login.needs_login_title(identity.name),
        project_id=identity.project_id,
        details={"browser_identity": identity.id, "name": identity.name},
        link=f"/p/{project}/browser?login={identity.id}",
    )
