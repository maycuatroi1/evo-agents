"""What an admin of a project does with another member's run of it: cancel, approve, rerun, list rerun candidates and
answer its decisions."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal, holds

ADMIN_NOTICE = "run_admin_action"
PROJECT_ADMIN, HUB_ADMIN = "project_admin", "hub_admin"
PASSED_TO = "passed_to"


@dataclass(frozen=True)
class OnBehalf:
    owner_id: int
    owner: str
    standing: str
    project: str

    @property
    def as_what(self) -> str:
        if self.standing == PROJECT_ADMIN:
            return f"an admin of project {self.project}"
        if self.standing == PASSED_TO:
            return "whom the decision was passed to"
        return "a hub admin"


def standing(user: Principal, access: ProjectAccess) -> str | None:
    if user.acts_for_run is not None:
        return None
    if holds(access.role, "admin"):
        return PROJECT_ADMIN
    return HUB_ADMIN if user.admin else None


def on_behalf(user: Principal, access: ProjectAccess, owner_id: int, owner: str) -> OnBehalf | None:
    if owner_id == user.user_id:
        return None
    held = standing(user, access)
    if held is None:
        raise LookupError(owner)
    return OnBehalf(owner_id, owner, held, access.name)


def acted(user: Principal, behalf: OnBehalf | None, did: str) -> str:
    if behalf is None:
        return f"{user.login} {did}"
    return f"{user.login}, {behalf.as_what}, {did} for {behalf.owner}, who dispatched it"


async def record_act(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    run_id: int,
    behalf: OnBehalf,
    action: str,
    did: str,
    *,
    decision_id: int | None = None,
    extra: dict | None = None,
) -> None:
    from evo_agents.hub.server.notifications.service.notifier import (
        NOTIFIER,
    )

    text = acted(user, behalf, did)
    body = {
        "text": text,
        "admin_action": action,
        "by": user.login,
        "as": behalf.standing,
        "dispatched_by": behalf.owner,
        **(extra or {}),
    }
    if decision_id is not None:
        body["decision_id"] = decision_id
    await write_event(conn, run_id, body)
    await NOTIFIER.notify(
        conn,
        user_id=behalf.owner_id,
        kind="notice",
        notice_kind=ADMIN_NOTICE,
        project_id=access.project_id,
        run_id=run_id,
        title=f"Run #{run_id}: {text}",
        body=text,
        details={
            "action": action,
            "by": user.login,
            "as": behalf.standing,
            "decision_id": decision_id,
            **(extra or {}),
        },
        link=NOTIFIER.run_link(access.name, run_id),
    )
