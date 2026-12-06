"""What a run whose model goes through the hub's gateway route gives each runtime (docs/credentials.md)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from evo_agents.hub.credentials.core import Lease
from evo_agents.hub.gateway_runs import GATEWAY

if TYPE_CHECKING:
    from evo_agents.worker.adapter import RunContext

PROVIDER = "evo_gateway"
NAME = "evo-agents gateway"
TOKEN = "EVO_GATEWAY_TOKEN"
MODEL = "EVO_GATEWAY_MODEL"
URL = "EVO_GATEWAY_URL"
CONFIG_CONTENT = "OPENCODE_CONFIG_CONTENT"
ANTHROPIC, OPENAI, RESPONSES = "anthropic", "openai", "openai-responses"
CLAUDE_DROPPED = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_CUSTOM_HEADERS",
)
CLAUDE_MODELS = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
)


def lease_of(leases: Iterable[Lease]) -> Lease | None:
    for lease in leases:
        if lease.kind == GATEWAY and lease.base_url and lease.value and lease.model:
            return lease
    return None


def anthropic_root(base_url: str) -> str:
    root = base_url.rstrip("/")
    return root.removesuffix("/v1")


def agent_env(lease: Lease, base_env: Mapping[str, str]) -> dict[str, str]:
    model, url = str(lease.model), str(lease.base_url)
    env = {MODEL: model, URL: url}
    if lease.api_format == ANTHROPIC:
        env.update({name: model for name in CLAUDE_MODELS})
        env.update(
            {
                "ANTHROPIC_BASE_URL": anthropic_root(url),
                "ANTHROPIC_AUTH_TOKEN": lease.value,
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            }
        )
    elif lease.api_format in (OPENAI, RESPONSES):
        env[TOKEN] = lease.value
    if lease.api_format == OPENAI:
        env[CONFIG_CONTENT] = opencode_content(url, model, base_env.get(CONFIG_CONTENT) or "")
    return env


def drops(lease: Lease | None, env_var: str | None) -> bool:
    return lease is not None and lease.api_format == ANTHROPIC and env_var in CLAUDE_DROPPED


def active(context: RunContext) -> bool:
    return MODEL in context.leased and bool(context.env.get(MODEL))


def opencode_content(url: str, model: str, own: str) -> str:
    try:
        content = json.loads(own) if own.strip() else {}
    except ValueError:
        content = {}
    content = content if isinstance(content, dict) else {}
    providers = content.get("provider") if isinstance(content.get("provider"), dict) else {}
    provider = {
        "npm": "@ai-sdk/openai-compatible",
        "name": NAME,
        "options": {"baseURL": url, "apiKey": "{env:" + TOKEN + "}"},
        "models": {model: {"name": model}},
    }
    return json.dumps({**content, "provider": {**providers, PROVIDER: provider}})


def opencode_model(context: RunContext) -> str | None:
    return f"{PROVIDER}/{context.env[MODEL]}" if active(context) else None


def codex_provider(context: RunContext) -> dict:
    return {"name": NAME, "base_url": context.env.get(URL) or "", "env_key": TOKEN, "wire_api": "responses"}


def codex_config(context: RunContext) -> dict:
    if not active(context):
        return {}
    return {"model_provider": PROVIDER, "model_providers": {PROVIDER: codex_provider(context)}}


def codex_args(context: RunContext) -> list[str]:
    if not active(context):
        return []
    table = ", ".join(f"{key} = {json.dumps(value)}" for key, value in codex_provider(context).items())
    return ["-c", f"model_provider={json.dumps(PROVIDER)}", "-c", f"model_providers.{PROVIDER}={{{table}}}"]
