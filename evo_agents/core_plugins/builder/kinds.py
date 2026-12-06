"""What a proposal of @builder changes (``evo_agents.core_plugins.builder.proposals``): the kinds of proposals, a
``Change`` and the ``Target`` it applies to, and the ``ProposalKind`` each kind is a subclass of, which
``proposals.KINDS`` maps the kinds to: where a change applies, how it is checked, applied and rolled back. A module
``*_changes`` holds the kinds of its proposals; ``records`` the base of a goal's, a problem's and an opportunity's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.core_plugins.builder.errors import NOTHING, ProposalError
from evo_agents.hub.server.hub_admin.service import settings as hub_settings
from evo_agents.hub.server.plugins.models.configs import Place
from evo_agents.hub.server.profile_store import Profile
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables.areas.settings import PROPOSAL_KINDS

(
    BRANDING,
    FEATURES,
    PLUGIN_CONFIG,
    AGENT,
    POLICY,
    PROBLEM,
    GOAL,
    OPPORTUNITY,
    PLUGIN,
    PLUGIN_INSTALL,
    PLUGIN_LISTING,
    SYSTEM,
) = PROPOSAL_KINDS


@dataclass(frozen=True)
class Change:
    kind: str
    target: dict
    sets: dict
    unset: tuple[str, ...]
    summary: str = ""
    evidence: tuple[dict, ...] = ()  # lines of evidence of a problem, as ``ProblemEvidenceWrite`` dumps them

    def stored(self) -> dict:
        kept = {"set": self.sets, "unset": list(self.unset)}
        return kept | ({"evidence": list(self.evidence)} if self.evidence else {})

    @property
    def evidence_only(self) -> bool:
        return self.kind in (PROBLEM, OPPORTUNITY) and bool(self.evidence) and not self.sets and not self.unset


@dataclass(frozen=True)
class Target:
    title: str
    version: int
    held: dict = field(default_factory=dict)  # the values it sets now; a profile's fields for an agent
    settings: hub_settings.Place | None = None
    config: Place | None = None
    schema: dict | None = None
    profile: Profile | None = None
    policy: dict | None = None  # the body of the policy's revision now, for a policy
    # the fields of the goal, problem or opportunity now as its route names them, {} for a new one
    record: dict | None = None
    names: dict = field(default_factory=dict)  # what the hub adds to the target it keeps: a goal's or problem's code


@dataclass(frozen=True)
class Writing:
    conn: AsyncConnection
    user: Principal
    access: ProjectAccess
    change: Change
    target: Target
    version: int
    hub_version: str
    proposal_id: int

    @property
    def note(self) -> str:
        return f"proposal {self.proposal_id} of @builder: {self.change.summary}"


class ProposalKind:
    async def locate(self, conn: AsyncConnection, access: ProjectAccess, change: Change, lock: bool) -> Target:
        raise NotImplementedError

    async def body(
        self, conn: AsyncConnection, access: ProjectAccess, change: Change, target: Target, hub_version: str
    ) -> Any:
        return change.sets

    async def problems(
        self, conn: AsyncConnection, access: ProjectAccess, change: Change, target: Target, hub_version: str
    ) -> list[str]:
        return []

    async def check(
        self, conn: AsyncConnection, access: ProjectAccess, change: Change, target: Target, hub_version: str
    ) -> None:
        refuse(await self.problems(conn, access, change, target, hub_version))

    async def write(self, w: Writing, body: Any, note: str, via: str) -> int:
        raise NotImplementedError

    async def apply(self, w: Writing) -> int:
        body = await self.body(w.conn, w.access, w.change, w.target, w.hub_version)
        return await self.write(w, body, w.note, f" proposal={w.proposal_id}")

    async def restored(self, w: Writing, before: int) -> tuple[Any, str]:
        raise NotImplementedError

    async def roll_back(self, w: Writing) -> int:
        before = w.version - 1
        body, note = await self.restored(w, before)
        return await self.write(w, body, note, f" proposal={w.proposal_id} copy-of={before}")


def copy_note(w: Writing, before: int) -> str:
    return f"rollback of proposal {w.proposal_id} of @builder: a copy of revision {before}"


def refuse(problems: list[str]) -> None:
    if problems:
        raise ProposalError(422, f"{'; '.join(problems)}; {NOTHING}")


def layer_problems(change: Change, target: Target, values: dict | None = None) -> list[str]:
    problems = [
        f"{name}: the layer does not set it, so there is nothing to unset"
        for name in change.unset
        if name not in target.held
    ]
    sets = change.sets if values is None else values
    same = all(target.held.get(name) == value for name, value in sets.items())
    if not problems and not change.unset and same:
        problems.append(f"{target.title} has these values already: it changes nothing")
    return problems


def said_by_pydantic(exc: ValidationError, what: str = "goal") -> str:
    return "; ".join(f"{'.'.join(map(str, error['loc'])) or what}: {error['msg']}" for error in exc.errors())
