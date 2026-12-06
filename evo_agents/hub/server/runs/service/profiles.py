"""The agent profile of a run where runs are dispatched, rerun, claimed and handed out; each refusal of an allowlist is
a 422 that says which allowlist leaves what out."""

from __future__ import annotations

import json
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import Text, and_, cast, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, JSONPATH
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import author, profiles
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.repository import pool_runs as pooled_runs
from evo_agents.hub.server.accounts.service import pool_runs as pool_accounts
from evo_agents.hub.server.autonomy.service import runs as run_autonomy
from evo_agents.hub.server.gateway.models.accounts import Asker
from evo_agents.hub.server.gateway.service import accounts as gateway_accounts
from evo_agents.hub.server.profile_store import Profile, by_handle, by_id, ensure_default
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import RunOrigin, RunProfile, available
from evo_agents.hub.server.runs.service import plugin_environments, plugin_runtimes
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.run_environments import HOST

NOTHING = "nothing was dispatched"


@dataclass(frozen=True)
class Chosen:
    profile: Profile
    model: str | None
    gateway: str | None = None

    def columns(self) -> dict:
        return {
            "profile_id": self.profile.id,
            "profile_version": self.profile.version,
            "gateway_provider": self.gateway,
        }

    def audit_text(self) -> str:
        return "" if self.profile.is_default else f" profile={self.profile.tag}"


@dataclass(frozen=True)
class Asked:
    kind: str
    runtime: str
    model: str | None
    pinned: object | None = None
    picked: tuple = ()
    selector: tuple = ()
    tolerations: tuple = ()


def _refuse(profile: Profile, why: str) -> HTTPException:
    return HTTPException(422, f"agent @{profile.handle} {why}; {NOTHING}")


async def profile_named(conn: AsyncConnection, user: Principal, access: ProjectAccess, handle: str) -> Profile:
    profile = await by_handle(conn, handle)
    missing = HTTPException(
        404, f"no agent @{handle} that you can see: see `evo-agents hub agent list --project {access.name}`"
    )
    if profile is None:
        raise missing
    if profile.project_id != access.project_id:
        try:
            other = await project_access(conn, user, profile.project)
        except HTTPException:
            raise missing from None
        if not holds(other.role, "writer"):
            raise HTTPException(
                403,
                f"agent @{handle} belongs to project {profile.project}, and a run under it needs the writer role "
                f"there too; you hold {other.role or 'no grant'}",
            )
        if not profiles.allows(profile.permissions, "project", access.name):
            raise _refuse(profile, f"of project {profile.project} does not take runs of project {access.name}")
    if profile.deleted_at is not None:
        raise _refuse(profile, f"was deleted at {profile.deleted_at.isoformat()} and takes no new run")
    return profile


def _model(profile: Profile, model: str | None) -> str | None:
    allow = profiles.allowed(profile.permissions, "model")
    if allow is None:
        return model
    if model is None:
        if not allow:
            raise _refuse(profile, "allows no model")
        return allow[0]
    if model not in allow:
        raise _refuse(profile, f"does not allow model {model}: it allows {', '.join(allow) or 'none'}")
    return model


def _runtime(profile: Profile, asked: Asked) -> None:
    allow = profiles.allowed(profile.permissions, "runtime")
    if allow is None:
        return
    if asked.runtime != "any" and asked.runtime not in allow:
        raise _refuse(profile, f"does not allow runtime {asked.runtime}: it allows {', '.join(allow) or 'none'}")
    if not allow:
        raise _refuse(profile, "allows no runtime")
    if asked.runtime == "any" and not any(name in runs.RUNTIMES for name in allow):
        raise _refuse(
            profile, f"allows only {', '.join(allow)}, and a run asking for any takes a runtime of the core: name one"
        )
    pinned = asked.pinned
    if pinned is not None and asked.runtime == "any":
        usable = [name for name in allow if name in runs.RUNTIMES and available(pinned.runtimes.get(name))]
        if not usable:
            raise _refuse(profile, f"allows {', '.join(allow)}, none of which worker {pinned.name} reports available")


def _rest(profile: Profile, asked: Asked) -> None:
    for picked in asked.picked:
        if not profiles.allows(profile.permissions, "credential", picked.name):
            raise _refuse(profile, f"does not allow the credential {picked.name} picked as the run's account")
    if asked.kind == "author" and not profiles.allows(profile.permissions, "skill", author.AUTHOR_SKILL):
        raise _refuse(profile, f"does not allow skill {author.AUTHOR_SKILL}, which an author run writes its plan with")
    pinned = asked.pinned
    needs = profiles.needs_worker(profile.permissions, profile.instructions)
    if pinned is not None and needs and runs.AGENT_PROFILES not in pinned.features:
        version = pinned.agent_version or "of an unknown version"
        raise HTTPException(
            409,
            f"worker {pinned.name} cannot take this run: its daemon (evo-agents {version}) does not say it applies "
            f"agent profiles, and agent @{profile.handle} limits tools, skills or models or has instructions: upgrade "
            f"it and restart its daemon; {NOTHING}",
        )
    _pinned_packs(profile, pinned)


async def _own_account(conn: AsyncConnection, profile: Profile, asked: Asked) -> None:
    if not asked.picked:
        return
    s = tables.secrets
    owned = set(
        (
            await conn.execute(
                select(s.c.env_var).where(
                    s.c.profile_id == profile.id,
                    s.c.kind == "env",
                    s.c.deleted_at.is_(None),
                    s.c.env_var.in_([picked.env_var for picked in asked.picked]),
                )
            )
        ).scalars()
    )
    for picked in asked.picked:
        if picked.env_var in owned:
            raise _refuse(
                profile,
                f"has accounts of its own for {picked.env_var}, which its runs take instead of yours: account "
                f"{picked.name} cannot be picked for it",
            )


def _pinned_packs(profile: Profile, pinned) -> None:
    if pinned is None:
        return
    why = profiles.packs_unfit(
        profile.packs,
        worker_id=pinned.id,
        agent_version=pinned.agent_version,
        features=pinned.features,
        plugins=pinned.plugins,
    )
    if why:
        raise HTTPException(
            409,
            f"worker {pinned.name} cannot take this run of agent @{profile.handle}: {why}. Dispatch it again once the "
            f"worker's heartbeat reports that, or dispatch it to another worker; {NOTHING}",
        )


async def _environment(conn: AsyncConnection, access: ProjectAccess, profile: Profile, asked: Asked) -> None:
    usable = await plugin_environments.check(conn, access.project_id, access.name, profile.handle, profile.permissions)
    pinned = asked.pinned
    if pinned is None:
        return
    why = plugin_environments.unfit(
        usable,
        worker_id=pinned.id,
        agent_version=pinned.agent_version,
        features=pinned.features,
        plugins=pinned.plugins,
    )
    if why:
        raise HTTPException(
            409,
            f"worker {pinned.name} cannot take this run: {why}. Dispatch it again once the worker's heartbeat reports "
            f"that, or dispatch it to another worker; {NOTHING}",
        )


async def choose(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, handle: str | None, asked: Asked
) -> Chosen:
    await plugin_runtimes.check(conn, access.project_id, access.name, asked.runtime)
    profile = await ensure_default(conn, access.project_id) if handle is None else None
    if profile is None:
        profile = await profile_named(conn, user, access, handle)  # pyright: ignore[reportArgumentType]  # no default: 404
    if (why := pool_accounts.needs_pool(profile, access.name)) is not None:
        raise HTTPException(422, why)
    _runtime(profile, asked)
    await _environment(conn, access, profile, asked)
    model = _model(profile, asked.model)
    _rest(profile, asked)
    await _own_account(conn, profile, asked)
    return Chosen(profile, model, await _gateway(conn, user, access, profile, asked, model))


async def _gateway(conn, user: Principal, access: ProjectAccess, profile: Profile, asked: Asked, model) -> str | None:
    asker = Asker(
        0,
        user.user_id,
        user.user_id,
        access.project_id,
        profile.id,
        profile.project_id,
        agent_owned=not profile.is_default,
        permissions=profile.permissions,
    )
    return await gateway_accounts.check_dispatch(conn, asker, asked, model)


async def rerun_choice(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, run_id: int, asked: Asked
) -> Chosen:
    r = tables.runs
    profile_id = (await conn.execute(select(r.c.profile_id).where(r.c.id == run_id))).scalar_one_or_none()
    profile = None if profile_id is None else await by_id(conn, profile_id)
    return await choose(conn, user, access, None if profile is None else profile.handle, asked)


def profile_rules():
    v = tables.agent_profile_versions
    return v, v.c.body["permissions"]


def allows_all(permissions, axis: str):
    return func.coalesce(permissions[axis]["mode"].astext, profiles.ALL) == profiles.ALL


def _packs_fit(version, features, plugins):
    packs = version.c.body["packs"]
    if runs.AGENT_PACKS not in (features or ()):
        return func.coalesce(func.jsonb_array_length(packs), 0) == 0
    path = cast(literal("$[*].plugin"), JSONPATH)
    named = func.coalesce(func.jsonb_path_query_array(packs, path), func.jsonb_build_array(), type_=JSONB)
    return named.contained_by(cast(literal(json.dumps(sorted(plugins or ()))), JSONB))


def claim_clause(
    name: str,
    runtimes: list[str],
    features,
    plugin_runtimes: list[str] = (),
    environments: list[str] = (),
    plugins: list[str] = (),
) -> object:
    r = tables.runs
    v, permissions = profile_rules()
    allow = permissions["runtime"]["allow"]
    conditions = [
        v.c.profile_id == r.c.profile_id,
        v.c.version == r.c.profile_version,
        or_(
            allows_all(permissions, "runtime"),
            allow.has_any(literal(runtimes, ARRAY(Text))),
            and_(r.c.runtime != "any", allow.has_any(literal(list(plugin_runtimes), ARRAY(Text)))),
        ),
        or_(
            allows_all(permissions, "environment"),
            permissions["environment"]["allow"].has_any(literal([HOST, *environments], ARRAY(Text))),
        ),
        _packs_fit(v, features, plugins),
    ]
    if runs.AGENT_PROFILES not in (features or ()):
        conditions += [allows_all(permissions, axis) for axis in ("tool", "skill", "model")]
        conditions.append(func.coalesce(v.c.body["instructions"].astext, "") == "")
    if runs.AGENT_HOME not in (features or ()):
        conditions.append(_default_or_not_claude(permissions, runtimes))
    held = run_autonomy.claim_clause(name, runtimes, features, environments, runtime_rule())
    return and_(or_(r.c.profile_id.is_(None), exists().where(*conditions)), held)


CLAUDE = "claude-code"


def _default_or_not_claude(permissions, runtimes: list[str]):
    r, ap = tables.runs, tables.agent_profiles
    default = select(ap.c.is_default).where(ap.c.id == r.c.profile_id).correlate(r).scalar_subquery()
    allow = permissions["runtime"]["allow"]
    if CLAUDE not in runtimes:
        picks_claude = literal(False)
    else:
        before = runtimes[: runtimes.index(CLAUDE)]
        allows_claude = or_(allows_all(permissions, "runtime"), allow.has_any(literal([CLAUDE], ARRAY(Text))))
        picks_claude = (
            allows_claude
            if not before
            else and_(
                ~allows_all(permissions, "runtime"),
                allow.has_any(literal([CLAUDE], ARRAY(Text))),
                ~allow.has_any(literal(before, ARRAY(Text))),
            )
        )
    return or_(
        func.coalesce(default, False),
        and_(r.c.runtime != CLAUDE, or_(r.c.runtime != "any", ~picks_claude)),
    )


def runtime_rule(axis: str = "runtime"):
    r = tables.runs
    v, permissions = profile_rules()
    return (
        select(permissions[axis])
        .where(v.c.profile_id == r.c.profile_id, v.c.version == r.c.profile_version)
        .scalar_subquery()
    )


def run_packs():
    r, v = tables.runs, tables.agent_profile_versions
    return (
        select(v.c.body["packs"])
        .where(v.c.profile_id == r.c.profile_id, v.c.version == r.c.profile_version)
        .scalar_subquery()
    )


def pick_runtime(asked: str, runtimes: list[str], rule: dict | None) -> str:
    if asked != "any":
        return asked
    allow = profiles.allowed({"runtime": rule}, "runtime") if rule else None
    return next(name for name in runtimes if allow is None or name in allow)


async def own_home(conn: AsyncConnection, run_id: int) -> bool:
    r, ap = tables.runs, tables.agent_profiles
    query = select(ap.c.is_default).join_from(r, ap, ap.c.id == r.c.profile_id).where(r.c.id == run_id)
    default = (await conn.execute(query)).scalar_one_or_none()
    return default is False or await pooled_runs.is_pooled(conn, run_id)


async def owner_setup(conn: AsyncConnection, run_id: int) -> bool:
    r, ap = tables.runs, tables.agent_profiles
    query = select(ap.c.is_default).join_from(r, ap, ap.c.id == r.c.profile_id).where(r.c.id == run_id)
    default = (await conn.execute(query)).scalar_one_or_none()
    return default is True and await pooled_runs.is_pooled(conn, run_id)


async def run_origin(conn: AsyncConnection, run_id: int) -> RunOrigin:
    r, u = tables.runs, tables.users
    query = select(u.c.login, u.c.github_id).join_from(r, u, u.c.id == r.c.dispatched_by).where(r.c.id == run_id)
    row = (await conn.execute(query)).one()
    return RunOrigin(login=row.login, github_id=row.github_id)


async def run_profile(conn: AsyncConnection, run_id: int) -> RunProfile | None:
    r, v = tables.runs, tables.agent_profile_versions
    query = (
        select(v.c.version, v.c.body)
        .join_from(r, v, (v.c.profile_id == r.c.profile_id) & (v.c.version == r.c.profile_version))
        .where(r.c.id == run_id)
    )
    row = (await conn.execute(query)).one_or_none()
    if row is None:
        return None
    body = row.body
    return RunProfile(
        handle=body["handle"],
        version=row.version,
        name=body["name"],
        instructions=body.get("instructions") or "",
        permissions=body["permissions"],
    )
