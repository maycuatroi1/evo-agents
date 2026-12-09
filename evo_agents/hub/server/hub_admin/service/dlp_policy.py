"""A project's data loss prevention policy (``evo_agents.hub.server.hub_admin.routes.dlp_policy``): its enforcement before a model call
leaves the hub, and what its routes read, set and inspect."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import dlp
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.hub_admin.models.dlp_policy import (
    Blocked,
    DlpCount,
    DlpFinding,
    DlpInspection,
    DlpPolicy,
    DlpPolicyWrite,
)
from evo_agents.hub.server.hub_admin.repository import dlp_policy as repository
from evo_agents.hub.server.hub_admin.repository import gateway_calls as calls
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import holds

log = logging.getLogger("evo_agents.hub.server.hub_admin.routes.dlp_policy")

OFF = dlp.Policy()
UNSET = dlp.Policy(kinds=())


async def policy_of(conn: AsyncConnection, project_id: int, unset: dlp.Policy = OFF) -> dlp.Policy:
    row = await repository.policy_rules(conn, project_id)
    if row is None:
        return unset
    return dlp.Policy(row.mode, tuple(row.kinds), tuple(row.keywords))


async def count(conn: AsyncConnection, project_id: int, surface: str, action: str, counts) -> None:
    await repository.add_counts(conn, project_id, surface, action, counts)


@dataclass(frozen=True)
class Call:
    run_id: int
    model: str | None
    sink: str | None


async def _settle(conn: AsyncConnection, project_id: int, surface: str, policy: dlp.Policy, scan, call: Call) -> str:
    action = "sent"
    if scan.counts and policy.on:
        action = "blocked" if scan.blocked else "redacted"
        await count(conn, project_id, surface, action, scan.counts)
    findings = dict(scan.counts)
    await calls.add_call(conn, project_id, call.run_id, surface, call.model, call.sink, action, findings)
    return action


def _passed(scan, action: str, surface: str, run_id: int) -> None:
    if action != "sent":
        log.info("dlp " + action, extra={"run_id": run_id, "surface": surface, "kinds": dict(scan.counts)})
    if scan.blocked:
        raise Blocked(scan.counts)


async def enforce(engine: AsyncEngine, project_id: int, surface: str, content: bytes, *, call: Call) -> bytes:
    async with UnitOfWork(engine) as conn:
        policy = await policy_of(conn, project_id, UNSET)
        made, scan = dlp.apply_bytes(policy, content)
        action = await _settle(conn, project_id, surface, policy, scan, call)
    _passed(scan, action, surface, call.run_id)
    return made


async def enforce_json(
    engine: AsyncEngine, project_id: int, surface: str, body: dict, *, call: Call, fresh: list[str] | None = None
) -> dict:
    async with UnitOfWork(engine) as conn:
        policy = await policy_of(conn, project_id, UNSET)
        if fresh is None:
            made, scan = dlp.apply_json(policy, body)
        else:
            scan = dlp.Scan("")
            for text in fresh:
                scan.add(dlp.apply(policy, text))
            made = body
            if policy.on:
                made, _ = dlp.apply_json(dlp.Policy("redact", policy.kinds, policy.keywords), body)
        action = await _settle(conn, project_id, surface, policy, scan, call)
    _passed(scan, action, surface, call.run_id)
    return made


def reader(access: ProjectAccess) -> None:
    if access.role is None:
        raise HTTPException(403, f"reading the DLP policy of project {access.name} needs a grant on it")


async def view(conn: AsyncConnection, access: ProjectAccess) -> DlpPolicy:
    row = await repository.policy_row(conn, access.project_id)
    counted = await repository.count_rows(conn, access.project_id)
    counts = [DlpCount(kind=r.kind, surface=r.surface, action=r.action, count=r.count) for r in counted]  # pyright: ignore[reportArgumentType]
    builtin: list[str] = list(dlp.CONTRACT_KEYWORDS)
    if row is None:
        return DlpPolicy(
            project=access.name,
            mode="off",
            kinds=list(dlp.DEFAULT_KINDS),
            keywords=[],
            builtin_keywords=builtin,
            updated_at=None,
            counts=counts,
        )
    return DlpPolicy(
        project=access.name,
        mode=row.mode,
        kinds=list(row.kinds),
        keywords=list(row.keywords),
        builtin_keywords=builtin,
        updated_at=row.updated_at.isoformat(),
        counts=counts,
    )


async def show(engine: AsyncEngine, user, project: str) -> DlpPolicy:
    async with repository.reading(engine) as conn:
        access = await project_access(conn, user, project)
        reader(access)
        return await view(conn, access)


async def write(engine: AsyncEngine, user, project: str, body: DlpPolicyWrite) -> DlpPolicy:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if not holds(access.role, "admin"):
            held = access.role or "no grant"
            raise HTTPException(
                403, f"setting the DLP policy of project {project} needs the admin role; you hold {held}"
            )
        values = {
            "mode": body.mode,
            "kinds": sorted(set(body.kinds), key=dlp.KINDS.index),
            "keywords": sorted({word.strip() for word in body.keywords if word.strip()}),
            "updated_by": user.user_id,
        }
        await repository.put_policy(conn, access.project_id, values)
        target = f"{project} mode={body.mode} kinds={len(values['kinds'])} keywords={len(values['keywords'])}"
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.DLP_POLICY,
            target=target,
            project_id=access.project_id,
        )
        return await view(conn, access)


async def inspect(engine: AsyncEngine, user, project: str, text: str) -> DlpInspection:
    async with repository.reading(engine) as conn:
        access = await project_access(conn, user, project)
        reader(access)
        policy = await policy_of(conn, access.project_id)
    scan = dlp.apply(policy, text)
    findings = [DlpFinding(kind=kind, count=n) for kind, n in sorted(scan.counts.items(), key=lambda k: k[0])]
    return DlpInspection(mode=policy.mode, blocked=scan.blocked, text=scan.text, findings=findings)  # type: ignore[arg-type]
