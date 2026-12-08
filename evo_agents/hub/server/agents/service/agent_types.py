"""The agent types the enabled plugins of a project contribute, how the project enables each, and how each profile's
text follows the installed manifest unless an admin edited it by hand."""

from __future__ import annotations

import re
from collections.abc import Iterable

from fastapi import Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import profiles
from evo_agents.hub.curator import core as curator
from evo_agents.hub.plugin.calls import enabled_in, enabled_plugins
from evo_agents.hub.server import audit
from evo_agents.hub.server.agents.models.agent_types import (
    BEHIND,
    EDITED,
    MATCHES,
    MAX_HANDLE,
    NOTHING,
    POINT,
    AgentType,
    AgentTypeIn,
    ProfileText,
)
from evo_agents.hub.server.agents.models.packs import AgentPackPin
from evo_agents.hub.server.agents.models.profiles import AgentPermissions
from evo_agents.hub.server.agents.repository import agent_types as repository
from evo_agents.hub.server.agents.repository.profiles import insert_profile
from evo_agents.hub.server.agents.service.packs import pinned
from evo_agents.hub.server.agents.service.profiles import new_version
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.profile_store import Profile, by_handle, create_pool, write_version
from evo_agents.hub.server.project_registry.models.projects import PRINTABLE, ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tasks import runs as task_runs

TEXT = ("name", "description", "instructions")


def contributed(manifest: dict, name: str) -> dict | None:
    return next((item for item in (manifest.get("contributes") or {}).get(POINT, ()) if item["name"] == name), None)


def template_text(item: dict) -> dict[str, str]:
    template = item.get("profile") or {}
    name = (template.get("name") or item.get("title") or item["name"])[: profiles.MAX_NAME_CHARS]
    if not re.fullmatch(PRINTABLE, name):
        name = item["name"]
    return {
        "name": name,
        "description": template.get("description") or "",
        "instructions": template.get("instructions") or "",
    }


def text_state(current: dict[str, str], item: dict, known: Iterable[dict]) -> ProfileText:
    if current == template_text(item):
        return MATCHES
    for manifest in known:
        earlier = contributed(manifest, item["name"])
        if earlier is not None and template_text(earlier) == current:
            return BEHIND
    return EDITED


def profile_text(profile: Profile) -> dict[str, str]:
    return {key: getattr(profile, key) for key in TEXT}


def row_text(row) -> dict[str, str]:
    return {key: getattr(row, f"profile_{key}") for key in TEXT}


def _admin(access: ProjectAccess, doing: str) -> None:
    if not holds(access.role, "admin"):
        held = access.role or "no grant"
        raise Forbidden(f"{doing} needs the admin role on project {access.name}; you hold {held}")


async def type_spend(conn: AsyncConnection, agent_type_id: int) -> float:
    return round(sum(curator.run_cost(usage) for usage in await repository.recent_usages(conn, agent_type_id)), 4)


async def type_hold(conn: AsyncConnection, agent_type_id: int, daily_usd: float) -> tuple[float, float, float]:
    floor = task_runs.run_floor(await repository.set_floor(conn, agent_type_id), daily_usd)
    spent = held = 0.0
    for usage, budget, over in await repository.held_runs(conn, agent_type_id):
        cost = curator.run_cost(usage)
        if over:
            spent += cost
            continue
        cap = (budget or {}).get("max_usd") if isinstance(budget, dict) else None
        cap = cap if isinstance(cap, int | float) and not isinstance(cap, bool) else floor
        held += max(min(floor, cap), cost)
    return round(spent, 4), round(held, 4), floor


async def type_left(conn: AsyncConnection, row, *, waits: str = "the task") -> tuple[float, str | None]:
    spent, held, floor = await type_hold(conn, row.id, row.daily_usd)
    problem = task_runs.left_problem(spent, held, floor, row.daily_usd, row.name, waits=waits)
    return task_runs.run_left(spent, held, row.daily_usd), problem


async def enabled_type(conn: AsyncConnection, project_id: int, plugin_id: int, name: str, *, lock: bool = False):
    return await repository.enabled_type(conn, project_id, plugin_id, name, lock=lock)


def _view(plugin: str, item: dict, row, spent: float, text: ProfileText | None = None) -> AgentType:
    environment = item.get("environment")
    return AgentType(
        plugin=plugin,
        name=item["name"],
        title=item.get("title"),
        description=item.get("description"),
        handle=row.handle if row is not None else item["profile"]["handle"],
        environment=f"{plugin}/{environment}" if environment else None,
        packs=[f"{plugin}/{pack}" for pack in item.get("packs") or ()],
        enabled=row is not None and row.disabled_at is None and row.profile_deleted_at is None,
        run_as=row.run_as if row is not None else None,
        daily_usd=row.daily_usd if row is not None else None,
        min_run_usd=row.min_run_usd if row is not None else None,
        effective_min_run_usd=(
            task_runs.run_floor(row.min_run_usd, row.daily_usd)
            if row is not None and row.daily_usd is not None
            else None
        ),
        spent_usd=spent,
        enabled_by=row.enabled_by if row is not None else None,
        enabled_at=row.enabled_at if row is not None else None,
        disabled_at=row.disabled_at if row is not None else None,
        profile_text=text,
    )


async def _row_state(conn: AsyncConnection, plugin_id: int, item: dict, row, known: dict[int, list[dict]]):
    if row is None or row.profile_deleted_at is not None:
        return None
    if row_text(row) == template_text(item):
        return MATCHES
    if plugin_id not in known:
        known[plugin_id] = await repository.manifests(conn, plugin_id)
    return text_state(row_text(row), item, known[plugin_id])


async def list_types(engine: AsyncEngine, user: Principal, project: str) -> list[AgentType]:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            raise Forbidden(f"reading the agent types of project {project} needs a grant on it")
        rows = {(row.plugin_id, row.name): row for row in await repository.project_types(conn, access.project_id)}
        found, known = [], {}
        for plugin in await enabled_plugins(conn, access.project_id):
            for item in (plugin.manifest.get("contributes") or {}).get(POINT, ()):
                row = rows.get((plugin.id, item["name"]))
                spent = await type_spend(conn, row.id) if row is not None else 0.0
                text = await _row_state(conn, plugin.id, item, row, known)
                found.append(_view(plugin.name, item, row, spent, text))
        return found


async def _contribution(conn: AsyncConnection, access: ProjectAccess, plugin: str, name: str):
    enabled = await enabled_in(conn, plugin, access.project_id)
    if enabled is None:
        raise Conflict(
            f"plugin {plugin} is not enabled in project {access.name}, or it is turned off: enable it with POST "
            f"/v1/projects/{access.name}/plugins/{plugin}/enable first; {NOTHING}"
        )
    item = contributed(enabled.manifest, name)
    if item is None:
        raise NotFound(
            f"plugin {plugin} {enabled.installed_version} contributes no agent type {name}: see GET "
            f"/v1/projects/{access.name}/agent-types"
        )
    return enabled, item


async def _member(conn: AsyncConnection, access: ProjectAccess, login: str) -> int:
    row = await repository.member_role(conn, access.project_id, login)
    if row is None or not holds(row.role, "writer"):
        held = "is no member of the hub" if row is None else f"holds {row.role or 'no grant'} there"
        raise Unprocessable(
            f"the runs of an agent type go under a writer of project {access.name}, and {login} {held}; {NOTHING}"
        )
    return row.id


def _permissions(plugin: str, item: dict) -> dict:
    try:
        stored = AgentPermissions.model_validate(item["profile"].get("permissions") or {}).stored()
    except ValidationError as exc:
        said = "; ".join(str(error["msg"]) for error in exc.errors())
        raise Unprocessable(
            f"agent type {item['name']} of plugin {plugin} has permissions no profile takes: {said}; {NOTHING}"
        ) from None
    if item.get("environment"):
        stored["environment"] = {"mode": profiles.ALLOWLIST, "allow": [f"{plugin}/{item['environment']}"]}
    return stored


async def _handle(conn: AsyncConnection, access: ProjectAccess, plugin: str, item: dict, wanted: str | None) -> str:
    own = item["profile"]["handle"]
    candidates = [wanted] if wanted else [own, f"{own}-{access.name}"[:MAX_HANDLE].rstrip("-")]
    held = await repository.taken_handles(conn, candidates)
    free = next((handle for handle in candidates if handle not in held), None)
    if free is not None:
        return free
    taken = " and ".join(f"@{handle}" for handle in candidates)
    raise Conflict(
        f"{taken}, the handle{'s' if len(candidates) > 1 else ''} agent type {item['name']} of plugin {plugin} would "
        f"take, {'are' if len(candidates) > 1 else 'is'} another agent's, deleted ones included, or a project's: name "
        f"a free one in handle; {NOTHING}"
    )


async def _create_profile(
    conn: AsyncConnection, user, access: ProjectAccess, plugin: str, item: dict, hub: str, wanted: str | None
) -> int:
    handle = await _handle(conn, access, plugin, item, wanted)
    pins = [AgentPackPin(plugin=plugin, name=pack) for pack in item.get("packs") or ()]
    values = {
        "handle": handle,
        **template_text(item),
        "color": profiles.default_color(handle),
        "avatar_sha256": None,
        "is_default": False,
        "permissions": _permissions(plugin, item),
        "packs": await pinned(conn, access.project_id, access.name, pins, hub),
    }
    profile_id = await insert_profile(conn, access.project_id, user.user_id, values)
    if profile_id is None:
        raise Conflict(
            f"@{handle}, the handle agent type {item['name']} of plugin {plugin} would take, was taken by another "
            f"agent meanwhile: {NOTHING}"
        )
    await write_version(conn, profile_id, 1, values, user.user_id)
    await create_pool(conn, profile_id, handle, access.project_id, user.user_id)
    await Auditor.of(conn, user, access).record(audit.AGENT_CREATE, f"{access.name}/@{handle} v1")
    return profile_id


def _target(access: ProjectAccess, plugin: str, name: str) -> str:
    return f"{access.name}/plugin:{plugin} agent-type:{name}"


async def _write_text(
    auditor: Auditor, profile: Profile, item: dict, plugin: str, installed: str, changed_by: int
) -> None:
    changes = {key: value for key, value in template_text(item).items() if getattr(profile, key) != value}
    if not changes:
        return
    version = await new_version(auditor.conn, profile, changes, changed_by)
    fields = ",".join(sorted(changes))
    target = f"{profile.project}/@{profile.handle} v{version} fields={fields} from=plugin:{plugin}@{installed}"
    await auditor.record(audit.AGENT_UPDATE, target)


async def follow_manifest(
    conn: AsyncConnection, plugin_id: int, plugin: str, manifest: dict, known: list[dict], user: Principal | None
) -> list[str]:
    followed = []
    for row in await repository.plugin_types(conn, plugin_id):
        item = contributed(manifest, row.name)
        if item is None:
            continue
        profile = await by_handle(conn, row.handle, lock=True)
        if profile is None or text_state(profile_text(profile), item, known) != BEHIND:
            continue
        changed_by = user.user_id if user is not None else row.enabled_by
        await _write_text(Auditor(conn, row.project_id, user), profile, item, plugin, manifest["version"], changed_by)
        followed.append(f"{row.project}/@{row.handle}")
    return followed


def _kept_profile(row, body: AgentTypeIn, plugin: str, name: str, project: str) -> None:
    if row is not None and row.profile_deleted_at is not None:
        raise Conflict(
            f"@{row.handle}, the profile of agent type {name}, was deleted, and a handle is never taken again: "
            f"{NOTHING}"
        )
    if row is not None and body.handle is not None and body.handle != row.handle:
        raise Conflict(
            f"agent type {name} of plugin {plugin} has its profile @{row.handle} in project {project}, and a "
            f"handle never changes: {NOTHING}"
        )


async def enable(
    engine: AsyncEngine, request: Request, user: Principal, project: str, plugin: str, name: str, body: AgentTypeIn
) -> AgentType:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        _admin(access, "enabling an agent type")
        if body.min_run_usd is not None and body.min_run_usd > body.daily_usd:
            raise Unprocessable(
                f"min_run_usd {body.min_run_usd} is above daily_usd {body.daily_usd}: a run could never be handed"
            )
        enabled, item = await _contribution(conn, access, plugin, name)
        run_as = await _member(conn, access, body.run_as)
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name, lock=True)
        _kept_profile(row, body, plugin, name, project)
        hub = request.app.state.hub_version
        if row is None:
            profile_id = await _create_profile(conn, user, access, plugin, item, hub, body.handle)
        else:
            profile_id = row.profile_id
            await _follow_one(conn, user, access, enabled, item, row.handle, force=False)
        values = {"profile_id": profile_id, "run_as": run_as, "daily_usd": body.daily_usd}
        if body.min_run_usd is not None:
            values["min_run_usd"] = body.min_run_usd
        values |= {"enabled_by": user.user_id, "disabled_at": None}
        await repository.put_type(conn, access.project_id, enabled.id, name, values)
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name)
        assert row is not None
        said = f" @{row.handle} run-as={row.run_as} daily-usd={body.daily_usd}"
        if body.min_run_usd is not None:
            said += f" min-run-usd={body.min_run_usd}"
        await Auditor.of(conn, user, access).record(audit.AGENT_TYPE_ENABLE, _target(access, plugin, name) + said)
        return _view(
            plugin, item, row, await type_spend(conn, row.id), await _row_state(conn, enabled.id, item, row, {})
        )


async def _follow_one(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, enabled, item: dict, handle: str, *, force: bool
) -> ProfileText:
    profile = await by_handle(conn, handle, lock=True)
    assert profile is not None
    state = text_state(profile_text(profile), item, await repository.manifests(conn, enabled.id))
    if state == BEHIND or (state == EDITED and force):
        auditor = Auditor.of(conn, user, access)
        await _write_text(auditor, profile, item, enabled.name, enabled.installed_version, user.user_id)
    return state


async def sync(engine: AsyncEngine, user: Principal, project: str, plugin: str, name: str, *, force: bool) -> AgentType:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        _admin(access, "syncing the profile of an agent type")
        enabled, item = await _contribution(conn, access, plugin, name)
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name, lock=True)
        if row is None:
            raise Conflict(
                f"agent type {name} of plugin {plugin} has no profile in project {project}: enable it first; {NOTHING}"
            )
        if row.profile_deleted_at is not None:
            raise Conflict(f"@{row.handle}, the profile of agent type {name}, was deleted: {NOTHING}")
        state = await _follow_one(conn, user, access, enabled, item, row.handle, force=force)
        if state == EDITED and not force:
            raise Conflict(
                f"@{row.handle} was edited by hand: its name, description or instructions are no version's of plugin "
                f"{plugin}; sync with force (--force) to replace them with those of {plugin} "
                f"{enabled.installed_version}; {NOTHING}"
            )
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name)
        assert row is not None
        return _view(plugin, item, row, await type_spend(conn, row.id), MATCHES)


async def disable(engine: AsyncEngine, user: Principal, project: str, plugin: str, name: str) -> AgentType:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        _admin(access, "turning off an agent type")
        enabled, item = await _contribution(conn, access, plugin, name)
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name, lock=True)
        if row is None or row.disabled_at is not None:
            raise Conflict(f"agent type {name} of plugin {plugin} is not enabled in project {project}")
        await repository.turn_off(conn, row.id)
        await Auditor.of(conn, user, access).record(audit.AGENT_TYPE_DISABLE, _target(access, plugin, name))
        row = await repository.enabled_type(conn, access.project_id, enabled.id, name)
        assert row is not None
        return _view(plugin, item, row, await type_spend(conn, row.id))
