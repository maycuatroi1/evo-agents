"""The core plugin guard: keeps the private names of a hub's projects out of the repos they publish (docs/guard.md)."""

import json
from pathlib import Path

SERVER = "evo_agents.core_plugins.guard.server"
CLI = json.loads(Path(__file__).with_name("cli.json").read_text(encoding="utf-8"))

MANIFEST = {
    "id": "guard",
    "version": "1.0.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Guard",
    "description": "Keeps the private names of the hub's projects out of the repos they publish: commits, pushes, "
    "pull requests, issues and releases.",
    "engines": {"evo-agents": ">=0.54"},
    "plugin_api": 1,
    "permissions": [],
    "contributes": {
        "routes": [
            {
                "name": "lists",
                "title": "The private names and published repos of a project",
                "python": f"{SERVER}:router",
            },
            {"name": "policy", "title": "The hub's policy, hashed", "prefix": "", "python": f"{SERVER}:policy_router"},
        ],
        "cli": CLI,
        "tables": [
            {"name": "guard_terms", "title": "The private names of each project"},
            {"name": "guard_targets", "title": "The repos each project publishes"},
        ],
    },
}
