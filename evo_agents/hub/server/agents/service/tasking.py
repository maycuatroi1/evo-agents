"""Whether an agent takes work, and whether a person may give it some: the rules a mention in a chat
(``chats.service.runs.hand_work``), an agent asking another agent (``agents.service.asks``, ``evo-agents worker agent ask``) and the list
of the agents a person may chat with share, so that they never disagree.

``work_home`` is the first: an agent takes work while it is not deleted and has a pool of its own
(``agents.service.placement.home_of``), or runs on the hub (profile ``runs_on`` hub: a job of the hub takes its turns, no worker
does, ``hub_runtime.core``), and ``takes_work`` reads the same for many agents at once. ``task_refusal`` is the
second: the person must hold writer on the agent's project, or any grant there for the agent of a settle chat they are
in (``attends``), and admin for an agent type a version of its plugin says takes work from the admins alone
(``admins_only``). ``role_refusal`` is that rule on a role already read. The texts are the refusals the thread shows.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.agents.models.placement import Home
from evo_agents.hub.server.agents.models.tasking import HUB
from evo_agents.hub.server.agents.repository import tasking as repository
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.profile_store import Profile
from evo_agents.hub.server.security import holds


def deleted_refusal(profile: Profile) -> str | None:
    if profile.deleted_at is not None:
        return f"@{profile.handle} was deleted: it takes no new work"
    return None


def no_pool_refusal(profile: Profile) -> str:
    return f"@{profile.handle} has no pool of its own: an admin adds one (`evo-agents worker pool`)"


async def work_home(conn: AsyncConnection, profile: Profile) -> tuple[Home | None, str | None]:
    refusal = deleted_refusal(profile)
    if refusal is not None:
        return None, refusal
    if profile.runs_on == HUB:
        return None, None
    home = await agent_placement.home_of(conn, profile.id)
    if home is None:
        return None, no_pool_refusal(profile)
    return home, None


async def takes_work(conn: AsyncConnection, profile_ids: list[int]) -> set[int]:
    if not profile_ids:
        return set()
    return await repository.takes_work(conn, profile_ids)


async def admins_only(conn: AsyncConnection, profile_id: int) -> bool:
    for row in await repository.type_manifests(conn, profile_id):
        for item in (row.manifest.get("contributes") or {}).get("agent_types") or ():
            if item.get("name") == row.name and item.get("mentioned_by") == "admin":
                return True
    return False


def role_refusal(profile: Profile, login: str, role: str | None, *, attends: bool, admins: bool) -> str | None:
    if role is None and attends:
        return (
            f"@{profile.handle} works for the members of project {profile.project} in this settle chat, and "
            f"{login} holds no grant there"
        )
    if not holds(role, "writer") and not attends:
        return (
            f"@{profile.handle} works for the writers of project {profile.project}, and {login} holds "
            f"{role or 'no grant'} there"
        )
    if not holds(role, "admin") and admins:
        return (
            f"@{profile.handle} takes work from the admins of project {profile.project} alone, and {login} holds "
            f"{role} there"
        )
    return None


async def task_refusal(
    conn: AsyncConnection, profile: Profile, user_id: int, login: str, *, attends: bool = False
) -> str | None:
    refusal = deleted_refusal(profile)
    if refusal is not None:
        return refusal
    role = await repository.project_role(conn, user_id, profile.project_id)
    admins = not holds(role, "admin") and await admins_only(conn, profile.id)
    return role_refusal(profile, login, role, attends=attends, admins=admins)
