"""``evo-agents hub market``: the plugin markets the hub reads, installing, buying and selling plugins."""

from __future__ import annotations

from evo_agents.clikit import Group
from evo_agents.hub.cli.market.buying import MARKET_BUY, MARKET_HUB_ID, MARKET_LICENSES
from evo_agents.hub.cli.market.catalog import (
    MARKET_INSTALL,
    MARKET_LIST,
    MARKET_REQUEST,
    MARKET_SHOW,
    install_github,
)
from evo_agents.hub.cli.market.orders import MARKET_CANCEL, MARKET_ORDERS, MARKET_PAID, MARKET_PAYOUT, MARKET_REVENUE
from evo_agents.hub.cli.market.publishers import PUBLISHER
from evo_agents.hub.cli.market.resources import INSTALLED_KEYS
from evo_agents.hub.cli.market.seller import (
    MARKET_BUNDLE,
    MARKET_LISTING,
    MARKET_SELLER,
    MARKET_SELLER_KEY,
    seller_key_json,
)
from evo_agents.hub.cli.market.sources import MARKET_SOURCE

__all__ = ["INSTALLED_KEYS", "MARKET", "PUBLISHER", "install_github", "seller_key_json"]

MARKET = Group(
    "market",
    "the plugin markets: browse them, install from them, add them",
    (
        MARKET_LIST,
        MARKET_SHOW,
        MARKET_INSTALL,
        MARKET_REQUEST,
        MARKET_SOURCE,
        MARKET_BUY,
        MARKET_LICENSES,
        MARKET_HUB_ID,
        MARKET_SELLER_KEY,
        MARKET_SELLER,
        MARKET_LISTING,
        MARKET_BUNDLE,
        MARKET_ORDERS,
        MARKET_PAID,
        MARKET_CANCEL,
        MARKET_REVENUE,
        MARKET_PAYOUT,
    ),
)
