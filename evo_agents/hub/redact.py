"""Secrets out of what leaves this machine: every string that looks like a credential becomes ``***``.
Standard library only: the hooks run on a core install."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import quote, unquote

from evo_agents.hub.log import MASK, MIN_SECRET_LENGTH, scrub
from evo_agents.secret_patterns import (
    ANTHROPIC_KEY,
    AWS_ACCESS_KEY_ID,
    GITLAB_TOKEN,
    GOOGLE_API_KEY,
    GOOGLE_OAUTH_TOKEN,
    HUGGING_FACE_TOKEN,
    NPM_TOKEN,
    OPENAI_KEY,
    PEM_PRIVATE_KEY,
    PROVIDER_KEYS,
    SENTENCE_PASSWORD,
    SLACK_TOKEN,
    STRIPE_KEY,
    TELEGRAM_BOT_TOKEN,
    TRAILING,
    URI_PASSWORD,
    sentence_password,
)

MIN_NAMED_LENGTH = 6
_SECRET_WORDS = r"TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|ACCESS_?KEY|SECRET_?KEY|PRIVATE_?KEY|CREDENTIALS?"
_NAMED = re.compile(
    r"""
    (?P<head>
        (?:\b[A-Z][A-Z0-9_]*?(?:"""
    + _SECRET_WORDS
    + r""")[A-Z0-9_]*\b                                           # GITHUB_TOKEN, AWS_SECRET_ACCESS_KEY
          |(?<!\[)["']?\b(?i:[a-z0-9_]*?(?:token|secret|password|passwd|passphrase|api_?key|access_?key|secret_?key
                |private_?key|client_secret))["']?)                  # "token":, client_secret =, apiKey:
        \s*[=:]\s*
        (?P<quote>["']?)
    )
    (?!\*\*\*|\[secret:)[^\s"'`,;&|)}\]]{6,}                      # not one replaced already, nor a reference
    """,
    re.VERBOSE,
)
SECRET_PATTERNS = (
    (ANTHROPIC_KEY, r"\g<head>" + MASK),
    (OPENAI_KEY, r"\g<head>" + MASK),
    (AWS_ACCESS_KEY_ID, MASK),
    (SLACK_TOKEN, r"\g<head>" + MASK),
    (GOOGLE_API_KEY, MASK),
    (GOOGLE_OAUTH_TOKEN, r"\g<head>" + MASK),
    (STRIPE_KEY, r"\g<head>" + MASK),
    (GITLAB_TOKEN, r"\g<head>" + MASK),
    (HUGGING_FACE_TOKEN, r"\g<head>" + MASK),
    (NPM_TOKEN, r"\g<head>" + MASK),
    (TELEGRAM_BOT_TOKEN, MASK),
    (re.compile(r"(?P<head>\bAuthorization\s*:\s*Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE), r"\g<head>" + MASK),
    (_NAMED, lambda found: _after_label(found)),
)


def _forms(value: str) -> set[str]:
    forms = {value, quote(value, safe="")}
    decoded = unquote(value)
    if decoded != value:
        forms.add(decoded)
    return {form for form in forms if len(form) >= MIN_SECRET_LENGTH}


def _sentence_password(found: re.Match) -> str:
    value = sentence_password(found)
    if value is None:
        return found[0]
    return found["head"] + MASK + found["value"][len(value) :]


def _after_label(found: re.Match) -> str:
    value = found[0][len(found["head"]) :].rstrip(TRAILING)
    if len(value) < MIN_NAMED_LENGTH:
        return found[0]
    return found["head"] + MASK + found[0][len(found["head"]) + len(value) :]


def _pem(found: re.Match) -> str:
    kind = found["kind"]
    return f"-----BEGIN {kind}PRIVATE KEY-----{MASK}-----END {kind}PRIVATE KEY-----"


def secret_forms(values: Iterable[str | None]) -> list[str]:
    forms = set()
    for value in values:
        if isinstance(value, str) and len(value) >= MIN_SECRET_LENGTH:
            forms |= _forms(value)
    return sorted(forms, key=len, reverse=True)


def redact(text: str, values: Iterable[str | None] = ()) -> str:
    return _redact(text, secret_forms(values))


def _redact(text: str, forms: list[str]) -> str:
    for form in forms:
        if form in text:
            text = text.replace(form, MASK)
    text = scrub(PEM_PRIVATE_KEY.sub(_pem, text))
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return SENTENCE_PASSWORD.sub(_sentence_password, text)


_AFTER_HEAD = (
    re.compile(r"(?P<head>\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"(?P<head>\bAuthorization\s*:\s*Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE),
    _NAMED,
)


def secret_spans(text: str) -> list[tuple[int, int]]:
    found = [match.span() for match in PEM_PRIVATE_KEY.finditer(text)]
    found += [match.span() for _, pattern in PROVIDER_KEYS for match in pattern.finditer(text)]
    found += [match.span("value") for match in URI_PASSWORD.finditer(text)]
    for pattern in _AFTER_HEAD:
        for match in pattern.finditer(text):
            value = text[match.end("head") : match.end()].rstrip(TRAILING)
            if len(value) >= MIN_NAMED_LENGTH:
                found.append((match.end("head"), match.end("head") + len(value)))
    for match in SENTENCE_PASSWORD.finditer(text):
        value = sentence_password(match)
        if value is not None:
            found.append((match.start("value"), match.start("value") + len(value)))
    spans: list[tuple[int, int]] = []
    for start, end in sorted(found, key=lambda span: (span[0], -span[1])):
        if spans and start < spans[-1][1]:
            continue
        spans.append((start, end))
    return spans


def redact_data(value, values: Iterable[str | None] = ()):
    return _redact_data(value, secret_forms(values))


def _redact_data(value, forms: list[str]):
    if isinstance(value, str):
        return _redact(value, forms)
    if isinstance(value, dict):
        return {_redact(str(key), forms): _redact_data(item, forms) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_data(item, forms) for item in value]
    return value
