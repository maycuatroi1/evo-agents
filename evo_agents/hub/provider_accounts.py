"""Provider accounts: an API key of a model provider kept on the hub with its endpoint, API format and models.
Standard library only, so the CLI shares it with the api."""

from __future__ import annotations

import re

API_FORMATS = ("openai", "anthropic", "openai-responses", "gemini")
PROVIDER_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
MAX_MODELS = 500
MAX_BASE_URL_CHARS = 2000


def model_refusal(name: str) -> str | None:
    if MODEL_NAME.fullmatch(name):
        return None
    return (
        f"{name[:60]!r} is not a model name: 1 to 200 letters, digits and . _ : / @ + -, starting with a letter or a "
        "digit"
    )


def unique_models(names: list[str]) -> list[str]:
    return list(dict.fromkeys(name.strip() for name in names if name.strip()))
