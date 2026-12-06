"""``evo-agents plugin test|pack|sign|keygen|market-check``: what the author of a plugin, or of a market, runs on
their own machine; :func:`tree` builds the ``plugin`` group."""

from __future__ import annotations

from evo_agents.clikit import Group


def tree() -> Group:
    """The ``plugin`` command."""
    from evo_agents.plugins.cli.conformance import TEST
    from evo_agents.plugins.cli.keygen import KEYGEN
    from evo_agents.plugins.cli.market_check import MARKET_CHECK
    from evo_agents.plugins.cli.pack import PACK
    from evo_agents.plugins.cli.sign import SIGN

    return Group(
        "plugin",
        "test, pack and sign a plugin on this machine",
        (TEST, PACK, SIGN, KEYGEN, MARKET_CHECK),
        dest="command",
    )


def register(sub) -> None:
    tree().attach(sub)
