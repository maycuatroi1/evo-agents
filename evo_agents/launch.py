"""The ``evo-agents`` script: an MCP server's command goes to the shared server before the CLI loads
(``evo_agents.shared_mcp.shim``), every other command to ``evo_agents.cli``."""

from __future__ import annotations

import sys


def main() -> int:
    from evo_agents.shared_mcp import shim

    served = shim.serve(sys.argv[1:])
    if served is not None:
        return served
    from evo_agents.cli import main as cli

    return cli()
