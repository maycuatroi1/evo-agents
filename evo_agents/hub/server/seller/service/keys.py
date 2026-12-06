"""Whether this hub sells plugins, and the seller's signing keys."""

from __future__ import annotations

import base64

from fastapi import HTTPException

from evo_agents.hub import payments
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.seller.models.seller import NOT_SELLING, SellerInfo
from evo_agents.plugins import license as lic
from evo_agents.plugins.signing import key_id


def selling(config: HubConfig) -> bool:
    return bool(config.seller_id and config.seller_key)


def seller_key(config: HubConfig) -> tuple[str, str]:
    if not selling(config):
        raise HTTPException(503, NOT_SELLING)
    public = lic.public_key_of(config.seller_key)  # pyright: ignore[reportArgumentType]
    return key_id(base64.b64decode(public)), public


def own_keys(config: HubConfig) -> dict[str, bytes]:
    found, public = seller_key(config)
    return {found: base64.b64decode(public)}


def seller_info(config: HubConfig) -> SellerInfo:
    found, public = seller_key(config) if selling(config) else (None, None)
    return SellerInfo(
        seller=config.seller_id,
        key_id=found,
        public_key=public,
        selling=selling(config),
        payment_instructions=payments.provider(config.seller_payment_instructions).instructions,  # pyright: ignore[reportAttributeAccessIssue]
        signal_project=config.seller_signal_project,
    )
