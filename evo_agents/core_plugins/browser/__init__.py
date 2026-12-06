"""The core plugin browser: the agent pack every run with a browser gets (docs/workers.md, The browser pack and the
login decision)."""

PLAYWRIGHT_MCP = "@playwright/mcp@0.0.83"
PACK = "browser"

MANIFEST = {
    "id": "browser",
    "version": "1.0.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Browser",
    "description": "The agent pack of a run with a browser: Playwright on the run's Chromium, and the rule to ask a "
    "person to sign in.",
    "engines": {"evo-agents": ">=0.16"},
    "plugin_api": 1,
    "permissions": [],
    "contributes": {
        "agent_packs": [
            {
                "name": PACK,
                "title": "Browser",
                "description": "Drives the run's own Chromium with Playwright, and asks a person to sign in at a "
                "login page.",
            }
        ]
    },
}
