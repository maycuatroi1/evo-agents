"""The provider and category of an account, read from the variable its secret sets (docs/credentials.md, Accounts).

A pure module that the server and the CLI both read."""

from __future__ import annotations

from typing import Literal, get_args

Provider = Literal["claude", "anthropic", "openai", "gitlab", "github", "notion", "lark", "ssh", "other"]
Category = Literal["model", "service"]
PROVIDERS: tuple[str, ...] = get_args(Provider)
CATEGORIES: tuple[str, ...] = get_args(Category)

_NAMES: dict[str, Provider] = {
    "CLAUDE_CODE_OAUTH_TOKEN": "claude",
    "ANTHROPIC_API_KEY": "anthropic",
    "OPENAI_API_KEY": "openai",
    "GH_TOKEN": "github",
}
_PREFIXES: tuple[tuple[str, Provider], ...] = (
    ("GITLAB_", "gitlab"),
    ("GITHUB_", "github"),
    ("NOTION_", "notion"),
    ("LARK_", "lark"),
    ("FEISHU_", "lark"),
    ("SSH_", "ssh"),
)
_SUFFIXES: tuple[tuple[str, Provider], ...] = (("_SSH_KEY", "ssh"),)
MODEL_PROVIDERS = frozenset({"claude", "anthropic", "openai"})
MODEL_ENV_VARS = tuple(sorted(name for name, provider in _NAMES.items() if provider in MODEL_PROVIDERS))


def provider_of(env_var: str) -> Provider:
    if env_var in _NAMES:
        return _NAMES[env_var]
    for prefix, provider in _PREFIXES:
        if env_var.startswith(prefix):
            return provider
    for suffix, provider in _SUFFIXES:
        if env_var.endswith(suffix):
            return provider
    return "other"


def category_of(provider: str) -> Category:
    return "model" if provider in MODEL_PROVIDERS else "service"
