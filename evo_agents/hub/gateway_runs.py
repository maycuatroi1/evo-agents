"""Runs on a provider account's model, through the model gateway behind the hub."""

from __future__ import annotations

import re

from evo_agents.hub.model import catalog as model_catalog

GATEWAY = "gateway"
GATEWAY_RUN_AGENT = (0, 46, 0)
RUNTIME_FORMATS = {"claude-code": "anthropic", "opencode": "openai", "codex": "openai-responses"}
GATEWAY_RUNTIMES = tuple(RUNTIME_FORMATS)
CUSTOM_PROVIDERS = ("custom-openai", "custom-anthropic")
CUSTOM_PREFIX = re.compile(r"evo-([1-9][0-9]{0,17})")
PICK_PREFIX = "gateway:"
ROUTE = "/v1"


def takes_gateway_runs(agent_version: str | None) -> bool:
    match = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", (agent_version or "").strip())
    if match is None:
        return False
    return tuple(int(part or 0) for part in match.groups()) >= GATEWAY_RUN_AGENT


def prefix_of(provider: str, secret_id: int) -> str | None:
    if provider in CUSTOM_PROVIDERS:
        return f"evo-{secret_id}"
    entry = model_catalog.find(provider)
    if entry is None or entry.get("via") != GATEWAY:
        return None
    return entry["alias"]


def model_name(prefix: str, model: str) -> str:
    return f"{prefix}/{model}"


def split(model: str | None) -> tuple[str, str] | None:
    if not model or "/" not in model:
        return None
    prefix, _, rest = model.partition("/")
    if not rest:
        return None
    if CUSTOM_PREFIX.fullmatch(prefix) or prefix in _aliases():
        return prefix, rest
    return None


def providers_of(prefix: str) -> tuple[str, ...]:
    if CUSTOM_PREFIX.fullmatch(prefix):
        return CUSTOM_PROVIDERS
    return tuple(entry["id"] for entry in model_catalog.providers() if entry["alias"] == prefix)


def custom_id(prefix: str) -> int | None:
    match = CUSTOM_PREFIX.fullmatch(prefix)
    return int(match.group(1)) if match else None


def _aliases() -> frozenset[str]:
    return frozenset(
        entry["alias"]
        for entry in model_catalog.providers()
        if entry.get("via") == GATEWAY and entry["id"] not in CUSTOM_PROVIDERS
    )
