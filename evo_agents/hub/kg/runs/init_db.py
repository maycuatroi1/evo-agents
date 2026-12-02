"""The rows of the kg_init runs (``kg_init_runs``) and what asks for one after a build: the database half of
``evo_agents.hub.kg.runs.init``, kept outside the server package because ``evo_agents.hub.kg.build.build`` calls ``on_build`` as it
records a build. A failure here never fails the build: ``on_build`` runs in a savepoint and logs what it could not do."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.runs import init as kg_init
from evo_agents.hub.kg.runs.base import KgRun, RunStore
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tables.areas.kg import INIT_ACTIVE


class InitStore(RunStore):
    """The kg_init runs, with the run that writes a run's starter questions and the profile each was given."""

    async def of_questions_run(self, conn: AsyncConnection, run_id: int):
        """The kg_init run whose starter questions review run ``run_id`` (lens kg_questions) writes, None when none is."""
        t = self.table
        query = select(t).where(t.c.questions_run_id == run_id).order_by(t.c.id.desc()).limit(1)
        return (await conn.execute(query)).first()

    async def last_profile(self, conn: AsyncConnection, project_id: int) -> Mapping | None:
        """The profile the project's newest kg_init run was given; None when it never had a run."""
        t = self.table
        found = await conn.scalar(
            select(t.c.profile)
            .where(t.c.project_id == project_id, t.c.profile.is_not(None))
            .order_by(t.c.id.desc())
            .limit(1)
        )
        return found if isinstance(found, dict) else None

    async def create(self, conn: AsyncConnection, project_id: int, via: str, why: list[str], **row: Any):
        """Queue a run of ``project_id`` given ``profile`` (a keyword of ``row``, None by default): (the row, True), or
        (the run in flight, False)."""
        profile = row.pop("profile", None)
        return await super().create(
            conn, project_id, via, why, **row, profile=None if profile is None else dict(profile)
        )


STORE = InitStore(tables.kg_init_runs, INIT_ACTIVE)


class KgInit(KgRun):
    """A build asks for a kg_init run when ``kg_init.wants_run`` says so: the project's first successful build with a
    knowledge config, or a profile that moved far from the last run's. A project with no run yet and an earlier build
    gets none: it waits to be called."""

    store = STORE
    queued = "kg init run queued"
    log = logging.getLogger(__name__)

    def wants_run(self, **facts: Any) -> tuple[str, list[str]] | None:
        why = kg_init.wants_run(**facts)
        return ("first_build" if facts["first_build"] else "profile", why) if why else None

    def prompt(self, **facts: Any) -> str:
        return kg_init.prompt(**facts)

    async def facts(
        self, conn: AsyncConnection, project_id: int, build_id: int, coverage: Mapping | None
    ) -> dict[str, Any] | None:
        profile = (coverage or {}).get("profile")
        if not isinstance(profile, dict) or not profile:
            return None
        c, b = tables.kg_configs, tables.kg_builds
        has_config = (await conn.execute(select(c.c.project_id).where(c.c.project_id == project_id))).first()
        earlier = await conn.scalar(
            select(func.count()).where(b.c.project_id == project_id, b.c.status == "succeeded", b.c.id != build_id)
        )
        previous = await STORE.last_profile(conn, project_id)
        return {
            "has_config": has_config is not None,
            "first_build": not earlier,
            "last_profile": previous,
            "profile": profile,
        }

    def row(self, facts: Mapping[str, Any]) -> dict[str, Any]:
        return {"profile": facts["profile"]}


KG_INIT = KgInit()
