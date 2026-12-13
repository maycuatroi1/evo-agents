"""What a project has set up of its features, for any member (``evo_agents.hub.server.project_registry.routes.project_setup``)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.models.project_setup import SETUP_FEATURES, FeatureSetup, ProjectSetup
from evo_agents.hub.server.project_registry.repository import project_setup as repository
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal


async def setup(engine: AsyncEngine, user: Principal, project: str) -> ProjectSetup:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        ready = await repository.readiness(conn, access.project_id)
    return ProjectSetup(project=project, features=[FeatureSetup(id=name, ready=ready[name]) for name in SETUP_FEATURES])
