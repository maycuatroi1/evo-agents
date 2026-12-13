"""The sandbox flag on the command line: ``hub project|agent|system|docs sandbox`` and ``hub org seat sandbox``."""

from __future__ import annotations

from evo_agents.clikit import Arg, Text
from evo_agents.hub.cli.base import when

OFF = Arg("--off", action="store_true", help="clear the flag: it is listed again")
SHOWN = Arg("--sandbox", action="store_true", help="the sandboxed ones too, whatever your Show sandbox says")


def body(off: bool) -> dict:
    return {"sandboxed": not off}


def shown(asked: bool) -> str | None:
    return "true" if asked else None


def view(what: str, found: dict) -> Text:
    if found.get("sandboxed_at"):
        return Text(
            f"{what} is sandbox since {when(found['sandboxed_at'])} UTC, by {found.get('sandboxed_by') or 'unknown'}: "
            "it is out of the lists people see unless they turn on Show sandbox, and runs as before."
        )
    return Text(f"{what} is no sandbox: it is in every list again.")
