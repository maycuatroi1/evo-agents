"""``evo-agents hub admin``: grants, users, row counts, the hub's channels, invites and project admin."""

from __future__ import annotations

from evo_agents.clikit import Group
from evo_agents.hub.cli.admin.channels import CHANNEL_LINK, CHANNEL_UNLINK, TELEGRAM, TELEGRAM_UNLINK
from evo_agents.hub.cli.admin.invites import INVITE
from evo_agents.hub.cli.admin.logs import LOGS
from evo_agents.hub.cli.admin.project import PROJECT
from evo_agents.hub.cli.admin.users import GRANT, REVOKE, STATS, USERS
from evo_agents.hub.cli.kg.pool import KG_POOL

ADMIN = Group(
    "admin",
    "users, grants and invite links (hub admins only)",
    [
        INVITE,
        PROJECT,
        KG_POOL,
        GRANT,
        REVOKE,
        USERS,
        STATS,
        LOGS,
        TELEGRAM,
        TELEGRAM_UNLINK,
        CHANNEL_LINK,
        CHANNEL_UNLINK,
    ],
)
