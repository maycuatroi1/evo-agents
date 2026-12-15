"""The shapes of the pages plugins add to a project's part of the web (``service.pages``), and the constants of their
tickets."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from evo_agents.hub.server.base.models import StrictModel
from evo_agents.plugins.manifest import PLUGIN_ID

UI_PREFIX = "/v1/plugin-ui/"
PAGES_DIR = "pages/"
DEFAULT_ICON = "puzzle"
TICKET_TTL_SECONDS = 12 * 3600
TICKET_STEP_SECONDS = 3600
TICKET = re.compile(r"([0-9]{1,12})\.([0-9a-f]{32})")
PURPOSE = "plugin-ui"
AREAS = ("business", "development", "improvement", "knowledge", "apps")
MENU_PINS = 3


class PluginPage(BaseModel):
    """A page a plugin adds to a project's part of the web."""

    name: str
    title: str = Field(description="its name in the project's menu and above the page")
    description: str
    icon: str = Field(description="the icon of its menu item, a name from the hub's set")
    menu: bool = Field(description="whether the project's menu lists it")
    native: bool = Field(description="a page of the hub's web itself (a core plugin's); false for a framed page")
    url: str | None = Field(
        description="what the web frames for an isolated plugin's page, a ticket inside it: only in a project that "
        "enabled the plugin, null otherwise and for a native page"
    )
    slot: str | None = Field(
        default=None,
        description="where the web shows the page instead of on a page of its own: decide, a panel of the project's "
        "Decisions page; null for a page of its own",
    )
    area: str | None = Field(
        default=None,
        description="the area of the project's menu its item sits in: business (the Business cycle), development "
        "(the Development cycle), improvement, knowledge or apps; null when the manifest names none, which the web "
        "shows in apps",
    )
    pinned: bool = Field(
        default=False,
        description="whether an admin of the project pinned it to the project's menu; the menu lists only the pages "
        "pinned once one is, and the Plugins page lists every page",
    )


PAGE_NAME = r"^[a-z][a-z0-9_-]{0,62}$"


class PinnedPage(StrictModel):
    """A plugin page pinned to a project's menu."""

    plugin: str = Field(pattern=PLUGIN_ID, description="the plugin's id, as its manifest gives it")
    page: str = Field(pattern=PAGE_NAME, description="the page's name, as the plugin's manifest gives it")


class PluginMenu(BaseModel):
    """The plugin pages pinned to a project's menu, in their order."""

    pinned: list[PinnedPage]
    limit: int = Field(description="how many pages a project may pin")


class PluginMenuWrite(StrictModel):
    """The plugin pages to pin to the project's menu, in their order; an empty list unpins every page."""

    pinned: list[PinnedPage] = Field(max_length=MENU_PINS)
