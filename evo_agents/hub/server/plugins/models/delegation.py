"""What a delegation of a call to the records API is (``service.delegation``): its token's shape, its header, and
what a call resolves to."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from evo_agents.hub.server.plugin_api.models.records import Reach

PERMISSION = "records:use"
HEADER = "X-Evo-On-Behalf-Of"
PREFIX = "evd_"
CHAT_RUN = "chat"
AGENT_SINK = "claude-code@anthropic"
SLACK = timedelta(seconds=60)


@dataclass(frozen=True)
class Resolved:
    reach: Reach
    role: str | None
