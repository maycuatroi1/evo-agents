"""The routes of the hub's features and their settings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.hub_admin.models.features import READ_REFUSALS, WRITE_REFUSALS, Features
from evo_agents.hub.server.hub_admin.service import features as service
from evo_agents.hub.server.hub_admin.service.settings import SettingsLayer, SettingsRollback, SettingsWrite
from evo_agents.hub.server.security import AdminUser, CurrentUser, admin

router = APIRouter(prefix="/v1", tags=["features"], responses={401: {"model": ErrorBody}})
admin_router = APIRouter(
    prefix="/v1/admin",
    tags=["features"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)


@router.get("/features", response_model=Features)
async def list_features(request: Request, user: CurrentUser) -> Features:
    """The features of the hub, whether each is on for the hub, and what each project's layer sets."""
    return await service.list_features(request.app.state.engine, user)


@admin_router.get("/features", response_model=SettingsLayer)
async def hub_features(request: Request) -> SettingsLayer:
    """The current version of the hub's own layer of features."""
    return await service.hub_layer(request.app.state.engine)


@admin_router.get("/features/versions", response_model=list[SettingsLayer])
async def hub_feature_versions(request: Request) -> list[SettingsLayer]:
    """Every version of the hub's own layer of features, the newest first."""
    return await service.hub_versions(request.app.state.engine)


@admin_router.post("/features", response_model=SettingsLayer, responses=WRITE_REFUSALS)
async def write_hub_features(request: Request, body: SettingsWrite, user: AdminUser) -> SettingsLayer:
    """Write the next version of the hub's own layer: the features ``values`` turns on or off, those ``unset``
    clears."""
    return await service.write_hub(request.app.state.engine, user, body)


@admin_router.post("/features/rollback", response_model=SettingsLayer, responses=WRITE_REFUSALS)
async def rollback_hub_features(request: Request, body: SettingsRollback, user: AdminUser) -> SettingsLayer:
    """Copy an older version of the hub's own layer of features as its next version."""
    return await service.rollback_hub(request.app.state.engine, user, body)


@admin_router.get("/projects/{project}/features", response_model=SettingsLayer, responses=READ_REFUSALS)
async def project_features(request: Request, project: ProjectName) -> SettingsLayer:
    """The current version of the project's layer of features."""
    return await service.project_layer(request.app.state.engine, project)


@admin_router.get("/projects/{project}/features/versions", response_model=list[SettingsLayer], responses=READ_REFUSALS)
async def project_feature_versions(request: Request, project: ProjectName) -> list[SettingsLayer]:
    """Every version of the project's layer of features, the newest first."""
    return await service.project_versions(request.app.state.engine, project)


@admin_router.post("/projects/{project}/features", response_model=SettingsLayer, responses=WRITE_REFUSALS)
async def write_project_features(
    request: Request, project: ProjectName, body: SettingsWrite, user: AdminUser
) -> SettingsLayer:
    """Write the next version of the project's layer: the features ``values`` turns on or off for the project, those
    ``unset`` clears, which then follow the hub's own layer."""
    return await service.write_project(request.app.state.engine, user, project, body)


@admin_router.post("/projects/{project}/features/rollback", response_model=SettingsLayer, responses=WRITE_REFUSALS)
async def rollback_project_features(
    request: Request, project: ProjectName, body: SettingsRollback, user: AdminUser
) -> SettingsLayer:
    """Copy an older version of the project's layer of features as its next version."""
    return await service.rollback_project(request.app.state.engine, user, project, body)
