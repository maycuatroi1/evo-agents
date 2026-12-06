"""The routes of push devices and push preferences."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Request, Response

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.push.models import (
    DeviceId,
    DeviceIn,
    PushConfig,
    PushDevice,
    PushDeviceList,
    PushTestResult,
)
from evo_agents.hub.server.push.service import devices
from evo_agents.hub.server.security import CurrentUser

config_router = APIRouter(prefix="/v1/push", tags=["push"])
router = APIRouter(prefix="/v1/me/push", tags=["push"], responses={401: {"model": ErrorBody}})


@config_router.get("/config", response_model=PushConfig)
async def push_config(request: Request) -> PushConfig:
    """The public VAPID key and the senders that are on; no sign-in needed."""
    return devices.push_config(request.app.state.config)


@router.post(
    "/devices",
    status_code=201,
    response_model=PushDevice,
    responses={409: {"model": ErrorBody}, 422: {"model": ErrorBody}},
)
async def add_device(request: Request, body: Annotated[DeviceIn, Body()], user: CurrentUser) -> PushDevice:
    """Add a push device of the caller's, or refresh it."""
    return await devices.add_device(request.app.state.engine, user, body)


@router.get("/devices", response_model=PushDeviceList)
async def list_devices(request: Request, user: CurrentUser) -> PushDeviceList:
    """The caller's push devices that push reaches, newest first."""
    return await devices.list_devices(request.app.state.engine, user)


@router.delete("/devices/{device_id}", status_code=204, responses={404: {"model": ErrorBody}})
async def remove_device(request: Request, device_id: DeviceId, user: CurrentUser) -> Response:
    """Remove a push device of the caller's; the pushes waiting for it go with it."""
    await devices.remove_device(request.app.state.engine, user, device_id)
    return Response(status_code=204)


@router.post(
    "/devices/{device_id}/test",
    response_model=PushTestResult,
    responses={404: {"model": ErrorBody}, 503: {"model": ErrorBody}},
)
async def try_device(request: Request, device_id: DeviceId, user: CurrentUser) -> PushTestResult:
    """Push a test notification to one of the caller's devices now."""
    return await devices.try_device(request.app.state.engine, request.app.state.config, user, device_id)
