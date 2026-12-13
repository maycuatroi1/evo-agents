"""The SQL of what a project has set up (``evo_agents.hub.server.project_registry.routes.project_setup``)."""

from __future__ import annotations

from sqlalchemy import and_, exists, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


def _readiness(project_id: int) -> dict:
    t = tables

    def held(table, *where):
        return exists().where(table.c.project_id == project_id, *where)

    curator_running = and_(
        held(t.charters),
        or_(not_(held(t.schedules)), held(t.schedules, t.schedules.c.paused_at.is_(None))),
    )
    reviewed = held(t.runs, t.runs.c.kind == "review", t.runs.c.schedule_night.is_not(None))
    return {
        "srs": held(t.srs.documents, t.srs.documents.c.archived_at.is_(None)),
        "merge_queue": or_(held(t.autonomy_policies), held(t.merge_queue)),
        "releases": held(t.release_schedules),
        "cron_jobs": held(t.cron_jobs),
        "browser": held(t.browser_identities),
        "curator": or_(curator_running, reviewed),
        "goals": held(t.goals),
        "problems": held(t.problems),
        "opportunities": held(t.opportunities),
        "signals": held(t.signal_keys, t.signal_keys.c.archived_at.is_(None)),
        "rules": held(t.rules),
        "skills": held(t.skills),
        "memories": held(t.memories, t.memories.c.deleted.is_(False)),
        "plans": held(t.plans),
        "kg": held(t.kg_builds),
    }


async def readiness(conn: AsyncConnection, project_id: int) -> dict[str, bool]:
    checks = _readiness(project_id)
    row = (await conn.execute(select(*(check.label(name) for name, check in checks.items())))).one()
    return {name: bool(row._mapping[name]) for name in checks}
