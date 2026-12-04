"""The routes of a copy of a secret between two hubs (``service.transfers``): POST /v1/secret-transfers and POST
/v1/secret-transfers/{token} on the hub the secret goes to, GET /v1/secret-transfers/{token}/key for the hub it comes
from, which asks it without a token of this hub, and POST /v1/secrets/{name}/seal on the hub it comes from."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.credentials.models.secrets import SecretName, SecretWritten
from evo_agents.hub.server.credentials.models.transfers import (
    SealedSecret,
    SecretSeal,
    TransferComplete,
    TransferKey,
    TransferOpen,
    TransferToken,
)
from evo_agents.hub.server.credentials.service import transfers
from evo_agents.hub.server.credentials.service.secrets import sealer_of
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(
    prefix="/v1", tags=["secrets"], dependencies=[route_autonomy.K8], responses={401: {"model": ErrorBody}}
)
key_router = APIRouter(prefix="/v1", tags=["secrets"])  # the public half of a request's key, for the other hub

REFUSALS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 409: {"model": ErrorBody}, 422: {"model": ErrorBody}}


@router.post("/secret-transfers", status_code=201, response_model=TransferKey, responses=REFUSALS)  # pyright: ignore[reportArgumentType]
async def open_transfer(request: Request, body: TransferOpen, user: CurrentUser, response: Response) -> TransferKey:
    """Open a request to copy the caller's secret here from another hub: one key pair, open TRANSFER_SECONDS."""
    opened = await transfers.open_transfer(request.app.state.engine, sealer_of(request), user, body)
    response.headers.update(NO_STORE)
    return opened


@key_router.get("/secret-transfers/{token}/key", response_model=TransferKey, responses={404: {"model": ErrorBody}})
async def transfer_key(request: Request, token: TransferToken, response: Response) -> TransferKey:
    """The public key of an open request, which the hub the secret comes from seals the value to."""
    found = await transfers.transfer_key(request.app.state.engine, token)
    response.headers.update(NO_STORE)
    return found


@router.post("/secret-transfers/{token}", response_model=SecretWritten, responses=REFUSALS)  # pyright: ignore[reportArgumentType]
async def complete_transfer(
    request: Request, token: TransferToken, body: TransferComplete, user: CurrentUser, response: Response
) -> SecretWritten:
    """Open the value sealed to the request's key and keep it as the caller's secret; the request is used then."""
    written = await transfers.complete(request.app.state.engine, sealer_of(request), user, token, body)
    response.headers.update(NO_STORE)
    return written


@router.post("/secrets/{name}/seal", response_model=SealedSecret, responses=REFUSALS)  # pyright: ignore[reportArgumentType]
async def seal_secret(
    request: Request, name: SecretName, body: SecretSeal, user: CurrentUser, response: Response
) -> SealedSecret:
    """Seal the caller's secret to the key of another hub's request, fetched from that hub: never in clear."""
    fetch = transfers.key_fetch_of(request)
    sealed = await transfers.seal_for(request.app.state.engine, sealer_of(request), user, name, body, fetch)
    response.headers.update(NO_STORE)
    return sealed
