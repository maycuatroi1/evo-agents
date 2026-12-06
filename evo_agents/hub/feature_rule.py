"""Whether a feature of the hub is on in a project (``evo_agents.hub.features.enabled``), as SQL.

Outside ``evo_agents.hub.server``, so the job worker uses it too."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import false, func, null, select, true
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import features
from evo_agents.hub.tables import core as tables

FEATURES = "features"


def feature_on(feature_id: str, project_id):
    feature = features.BY_ID[feature_id]
    s = tables.hub_settings.c

    def layer(where):
        newest = select(s["values"][feature_id].as_boolean()).where(s.kind == FEATURES, where)
        return newest.order_by(s.version.desc()).limit(1).scalar_subquery()

    own = layer(s.project_id == project_id) if feature.per_project() else null()
    return func.coalesce(own, layer(s.project_id.is_(None)), true() if feature.default else false())


async def on_since(conn: AsyncConnection, feature_id: str, project_id: int) -> datetime | None:
    s = tables.hub_settings.c
    for where in (s.project_id == project_id, s.project_id.is_(None)):
        query = (
            select(s.changed_at, s["values"].label("plain")).where(s.kind == FEATURES, where).order_by(s.version.desc())
        )
        rows = (await conn.execute(query)).all()
        if not rows or feature_id not in rows[0].plain:
            continue
        since = None
        for row in rows:
            if row.plain.get(feature_id) is not True:
                break
            since = row.changed_at
        return since
    return None
