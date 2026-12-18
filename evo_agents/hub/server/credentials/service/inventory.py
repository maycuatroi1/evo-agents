"""Every member's and agent's credentials for a hub admin: metadata only, each read audited."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.accounts import account_state
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.models.choice import RELOGIN_REASON
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.inventory import ENDS_SOON_DAYS, AdminCredential
from evo_agents.hub.server.credentials.repository import inventory as repository
from evo_agents.hub.server.security import Principal

FILTERS = ("owner", "project", "kind", "state")


def state_of(row) -> str:
    expires_at = None if row.oauth else row.expires_at
    state = account_state(row.paused_at, row.cooldown_until, expires_at, row.now)
    if row.oauth and state == "cooling" and (row.cooldown_reason or "").startswith(RELOGIN_REASON):
        return "needs-relogin"
    if state == "ready" and expires_at is not None and expires_at <= row.now + timedelta(days=ENDS_SOON_DAYS):
        return "ends-soon"
    return state


def credential_of(row) -> AdminCredential:
    values = {key: value for key, value in row._mapping.items() if key in AdminCredential.model_fields}
    return AdminCredential(**values, state=state_of(row))


def audit_target(**filters: str | None) -> str:
    given = [f"{key}={filters[key]}" for key in FILTERS if filters.get(key) is not None]
    return " ".join(given) or "all"


async def credentials(
    engine: AsyncEngine,
    user: Principal,
    owner: str | None,
    project: str | None,
    kind: str | None,
    state: str | None,
) -> list[AdminCredential]:
    target = audit_target(owner=owner, project=project, kind=kind, state=state)
    async with UnitOfWork(engine) as conn:
        await audit.record(
            conn, actor_id=user.user_id, token_id=user.token_id, action=audit.CREDENTIAL_ADMIN_LIST, target=target
        )
        rows = await repository.credential_rows(conn, owner, project, kind)
    listed = [credential_of(row) for row in rows]
    return listed if state is None else [credential for credential in listed if credential.state == state]
