"""``evo-agents hub openapi``: print the hub API's OpenAPI document, the contract web/ generates its client from.
Built over a placeholder configuration, so the output is the same on every machine for one checkout."""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

log = logging.getLogger("evo_agents.hub")

PLACEHOLDER_DSN = "postgresql://openapi.invalid/evo_hub"
# Python 3.13 renamed two HTTP status phrases; keep 3.12's so schema.d.ts is the same on every supported Python.
PHRASES = {"Unprocessable Content": "Unprocessable Entity", "Content Too Large": "Request Entity Too Large"}


def _old_phrases(node):
    if isinstance(node, dict):
        return {key: _old_phrases(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_old_phrases(value) for value in node]
    return PHRASES.get(node, node) if isinstance(node, str) else node


def document() -> dict:
    from evo_agents.hub.config.core import HubConfig
    from evo_agents.hub.server.app import create_app

    config = HubConfig(dsn=PLACEHOLDER_DSN, data_dir=Path(tempfile.gettempdir()) / "evo-hub-openapi")
    return _old_phrases(create_app(config).openapi())


def render(spec: dict) -> str:
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"
