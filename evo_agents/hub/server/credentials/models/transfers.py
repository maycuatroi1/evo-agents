"""The shapes of a copy of a secret between two hubs (``routes.transfers``, ``service.transfers``): the request the
hub it goes to opens, the key the hub it comes from fetches, and the sealed value the CLI carries from one to the other
without opening it."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import Path
from pydantic import Field

from evo_agents.hub.credentials.core import SECRET_NAME
from evo_agents.hub.server.base.models import PROJECT_NAME, StrictModel

MAX_HUB_URL_CHARS = 2000
TRANSFER_TOKEN = r"[A-Za-z0-9_-]{32}"  # secrets.token_urlsafe(TOKEN_BYTES) of service.transfers
MAX_SEALED_CHARS = 20000  # base64 of a value of MAX_SECRET_BYTES with its kind and target, and room to spare

TransferToken = Annotated[str, Path(pattern=f"^{TRANSFER_TOKEN}$", description="the random name of the request")]


class TransferOpen(StrictModel):
    """POST /v1/secret-transfers: a request to copy the caller's secret ``name`` from the hub at ``source`` here."""

    name: str = Field(pattern=f"^{SECRET_NAME.pattern}$", description="the secret's name, on both hubs")
    source: str = Field(
        min_length=1, max_length=MAX_HUB_URL_CHARS, description="the URL of the hub the secret comes from"
    )
    project: str | None = Field(
        None,
        pattern=PROJECT_NAME,
        description="the project of this hub it is bound to, on which the caller holds writer (admin for kind "
        "forge); left out for a personal secret",
    )


class TransferKey(StrictModel):
    """The public half of a request's key pair, which the hub the secret comes from seals the value to."""

    id: int = Field(description="the request's id on this hub, which both audit rows name")
    token: str
    name: str = Field(description="the secret the request is for: no other opens with it")
    public_key: str = Field(description="X25519, 32 bytes raw, in base64")
    expires_at: datetime = Field(description="after this the request is refused")


class SealedValue(StrictModel):
    """A value sealed to a request's key (``sealing.seal_to``): nothing in it reads as the value."""

    epk: str = Field(max_length=100, description="the public key drawn for this value alone, base64")
    nonce: str = Field(max_length=100, description="AES-GCM's nonce, base64")
    ciphertext: str = Field(max_length=MAX_SEALED_CHARS, description="the value with its kind and target, base64")


class SecretSeal(StrictModel):
    """POST /v1/secrets/{name}/seal: seal the caller's secret to the key of request ``transfer`` of the hub at
    ``to``, which this hub fetches from that hub itself."""

    to: str = Field(min_length=1, max_length=MAX_HUB_URL_CHARS, description="the URL of the hub it goes to")
    transfer: str = Field(pattern=f"^{TRANSFER_TOKEN}$", description="the token of that hub's request")


class SealedSecret(StrictModel):
    """What the hub the secret comes from gives the CLI: the value sealed to the other hub's key, never in clear."""

    to: str
    transfer: str
    sealed: SealedValue


class TransferComplete(StrictModel):
    """POST /v1/secret-transfers/{token}: the sealed value, for this hub to open and keep as the caller's secret."""

    sealed: SealedValue
