"""Pages of plugins on the hub's web: what a project's menu lists, and the tickets of framed pages' URLs."""

from __future__ import annotations

import hmac
import time

from evo_agents.hub.server.plugins.models.pages import (
    AREAS,
    DEFAULT_ICON,
    PAGES_DIR,
    PURPOSE,
    TICKET,
    TICKET_STEP_SECONDS,
    TICKET_TTL_SECONDS,
    UI_PREFIX,
    PluginPage,
)
from evo_agents.hub.server.security import keyed_digest


def _mac(secret: str, plugin: str, project: str, sha256: str, expires: int) -> str:
    return keyed_digest(secret, PURPOSE, f"{plugin}\n{project}\n{sha256}\n{expires}")[:32]


def ticket(secret: str, plugin: str, project: str, sha256: str, now: float | None = None) -> str:
    moment = int(time.time() if now is None else now)
    expires = moment - moment % TICKET_STEP_SECONDS + TICKET_STEP_SECONDS + TICKET_TTL_SECONDS
    return f"{expires}.{_mac(secret, plugin, project, sha256, expires)}"


def ticket_live(given: str, now: float | None = None) -> bool:
    found = TICKET.fullmatch(given)
    return found is not None and int(found[1]) > (time.time() if now is None else now)


def ticket_ok(secret: str | None, plugin: str, project: str, sha256: str, given: str, now: float | None = None) -> bool:
    if not secret or not ticket_live(given, now):
        return False
    expires, _, mac = given.partition(".")
    return hmac.compare_digest(mac, _mac(secret, plugin, project, sha256, int(expires)))


def page_url(secret: str, plugin: str, project: str, sha256: str, entry: str, now: float | None = None) -> str:
    return f"{UI_PREFIX}{plugin}/{project}/{ticket(secret, plugin, project, sha256, now)}/{entry[len(PAGES_DIR) :]}"


def pages_of(
    manifest: dict, plugin: str, project: str, sha256: str, enabled: bool, secret: str | None
) -> list[PluginPage]:
    isolated = manifest.get("tier", "isolated") == "isolated"
    from_ui = not isolated and bool(manifest.get("ui"))
    found = []
    for item in (manifest.get("contributes") or {}).get("pages") or []:
        entry = item.get("entry")
        native = not isolated and not (from_ui and entry)
        framed = not native and enabled and bool(secret)
        found.append(
            PluginPage(
                name=item["name"],
                title=item.get("title") or manifest.get("name") or plugin,
                description=item.get("description", ""),
                icon=item.get("icon", DEFAULT_ICON),
                menu=item.get("menu", True) and not item.get("slot"),
                native=native,
                url=page_url(secret, plugin, project, sha256, entry) if framed and entry else None,  # pyright: ignore[reportArgumentType]
                slot=item.get("slot"),
                area=item.get("area") if item.get("area") in AREAS else None,
            )
        )
    return found
