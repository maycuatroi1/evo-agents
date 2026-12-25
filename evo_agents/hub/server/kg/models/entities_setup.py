"""The shape of the entities step's setup (``evo_agents.hub.server.kg.routes.entities_setup``) and the strategy a click
turns on."""

from __future__ import annotations

from pydantic import BaseModel, Field

from evo_agents.hub.server.kg.models.graph import Build
from evo_agents.hub.server.kg.models.settings import MAX_REASON_CHARS

ENTITY_STRATEGY = "entity-graph-api"
ENTITY_ALL_STRATEGY = "entity-graph-all"
AGENT_MAP_STRATEGY = "entity-graph-agent"
DEFAULT_REASON = "entity graph view"
CONFIG_REASON = "entity model settings"
DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1"
DEFAULT_KEY_ENV = "OPENROUTER_API_KEY"
IN_FLIGHT = ("queued", "running")
NO_CONFIG = "project {project} has no knowledge config on the hub yet: `evo-agents hub kg push` sends it first"


class EntityModelPreset(BaseModel):
    model: str = Field(description="model id sent to the endpoint")
    label: str = Field(description="short human label")
    url: str = Field(description="OpenAI-compatible endpoint base URL")
    key_env: str = Field(description="environment variable or hub secret name for the endpoint key")
    price_in: float = Field(description="input price in USD per million tokens")
    price_out: float = Field(description="output price in USD per million tokens")


ENTITY_MODEL_PRESETS: tuple[EntityModelPreset, ...] = (
    EntityModelPreset(
        model="deepseek/deepseek-v4.1-flash",
        label="DeepSeek V4.1 Flash",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.05,
        price_out=0.24,
    ),
    EntityModelPreset(
        model="deepseek/deepseek-v4.1-flash-1214",
        label="DeepSeek V4.1 Flash 1214",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.02,
        price_out=0.1,
    ),
    EntityModelPreset(
        model="qwen/qwen3.7-flash",
        label="Qwen 3.7 Flash",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.03,
        price_out=0.13,
    ),
    EntityModelPreset(
        model="deepseek/deepseek-v4-flash",
        label="DeepSeek V4 Flash",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.09,
        price_out=0.18,
    ),
    EntityModelPreset(
        model="openai/gpt-5-nano",
        label="GPT-5 Nano",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.05,
        price_out=0.4,
    ),
    EntityModelPreset(
        model="google/gemini-2.5-flash-lite",
        label="Gemini 2.5 Flash Lite",
        url=DEFAULT_OPENROUTER_URL,
        key_env=DEFAULT_KEY_ENV,
        price_in=0.1,
        price_out=0.4,
    ),
)

PRESETS_BY_MODEL: dict[str, EntityModelPreset] = {preset.model: preset for preset in ENTITY_MODEL_PRESETS}


class SetupConfigBody(BaseModel):
    model: str | None = Field(None, min_length=1, max_length=80, description="model id for entity extraction")
    url: str | None = Field(None, max_length=200, description="OpenAI-compatible endpoint base URL")
    key_env: str | None = Field(None, max_length=80, description="env var or hub secret holding the API key")
    price_in: float | None = Field(None, ge=0, description="input price in USD per million tokens")
    price_out: float | None = Field(None, ge=0, description="output price in USD per million tokens")
    max_cost: float | None = Field(None, ge=0, description="USD ceiling per manual extraction build")
    manual: bool | None = Field(
        None, description="true keeps automatic builds memo-only; false runs extraction on every build"
    )
    reason: str | None = Field(None, max_length=MAX_REASON_CHARS)


class SetupBody(SetupConfigBody):
    pass


class SetupOut(BaseModel):
    strategy: str | None = Field(description="the strategy the project's builds follow; null for none")
    step_on: bool = Field(description="whether that strategy has the entities step")
    turns_on: str = Field(description="the strategy a writer's click sets while the step is off")
    sink: str | None = Field(description="the sink the entities mapping sends text through; null for a local model")
    sink_problem: str | None = Field(description="why that sink would take no item, as a build says; null when it can")
    can_change: bool = Field(description="whether the reader may configure and trigger entity extraction (writer role)")
    building: Build | None = Field(description="the newest build queued or running")
    queued: bool | None = Field(None, description="POST only: false when a build was waiting already")
    model: str | None = Field(None, description="configured entity extraction model, or the default when unset")
    url: str | None = Field(None, description="configured OpenAI-compatible endpoint URL; null for command models")
    key_env: str | None = Field(None, description="configured key env var name; null when none")
    price_in: float | None = Field(None, description="input price in USD per million tokens")
    price_out: float | None = Field(None, description="output price in USD per million tokens")
    max_cost: float | None = Field(None, description="USD ceiling per manual extraction build")
    manual: bool = Field(True, description="true when automatic builds reuse memo only and wait for a manual trigger")
    presets: list[EntityModelPreset] = Field(
        default_factory=list, description="suggested low-cost OpenRouter models for entity extraction"
    )
