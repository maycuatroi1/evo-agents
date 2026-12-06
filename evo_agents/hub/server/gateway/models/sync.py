"""What the sync of the model gateway (``service.sync``) wants of it: its intervals, the name of a connection the hub
made, and what one provider account makes of the gateway."""

from __future__ import annotations

import re
from dataclasses import dataclass

INTERVAL_SECONDS = 60.0
QUOTA_INTERVAL = 300.0
DEBOUNCE_SECONDS = 0.2
# held by one round, so the old and new api of a deploy never reconcile at once
ROUND_LOCK = "evo-hub/gateway-sync"
ROUND_LOCK_WAIT = 30.0
NAME = re.compile(r"evo-(\d+)-([0-9a-f]{16})")
NODE_KINDS = {"custom-openai": "openai-compatible", "custom-anthropic": "anthropic-compatible"}


@dataclass(frozen=True)
class Wanted:
    secret_id: int
    provider: str
    base_url: str
    api_format: str
    key: str
    active: bool
    fingerprint: str
    override: str | None = None

    @property
    def name(self) -> str:
        return f"evo-{self.secret_id}-{self.fingerprint}"

    @property
    def node_name(self) -> str:
        return f"evo-{self.secret_id}"

    @property
    def node_kind(self) -> str | None:
        return NODE_KINDS.get(self.provider)

    @property
    def api_type(self) -> str:
        return "responses" if self.api_format == "openai-responses" else "chat"
