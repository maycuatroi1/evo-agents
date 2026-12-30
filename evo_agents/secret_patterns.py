"""Patterns that find secrets in text (provider keys, PEM keys, URI and sentence passwords) for the hub and the KG.

Standard library only, outside ``evo_agents.hub``: the hook, the hub's logging and the KG all run on a core install."""

from __future__ import annotations

import re

PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?P<kind>[A-Z0-9 ]*?)PRIVATE KEY-----(?:[\s\S]*?-----END (?P=kind)PRIVATE KEY-----|[\s\S]*\Z)"
)

ANTHROPIC_KEY = re.compile(r"\b(?P<head>sk-ant-)[A-Za-z0-9_-]{8,}")
OPENAI_KEY = re.compile(r"\b(?P<head>sk-)(?!ant-)[A-Za-z0-9_-]{20,}")
AWS_ACCESS_KEY_ID = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|A3T[A-Z0-9])[A-Z0-9]{16}\b")
SLACK_TOKEN = re.compile(r"\b(?P<head>xox[abposr]-|xapp-)[A-Za-z0-9-]{10,}")
GOOGLE_API_KEY = re.compile(r"\bAIza[0-9A-Za-z_-]{35}")
GOOGLE_OAUTH_TOKEN = re.compile(r"\b(?P<head>ya29\.)[A-Za-z0-9_-]{20,}")
STRIPE_KEY = re.compile(r"\b(?P<head>[sr]k_live_)[A-Za-z0-9]{16,}")
GITLAB_TOKEN = re.compile(r"\b(?P<head>glpat-)[A-Za-z0-9_-]{20,}")
HUGGING_FACE_TOKEN = re.compile(r"\b(?P<head>hf_)[A-Za-z0-9]{30,}")
NPM_TOKEN = re.compile(r"\b(?P<head>npm_)[A-Za-z0-9]{30,}")
GITHUB_TOKEN = re.compile(r"\b(?P<head>gh[opsur]_|github_pat_)[A-Za-z0-9_]{16,}")
HUB_TOKEN = re.compile(r"\b(?P<head>ev[hswrinjakx]_)[A-Za-z0-9_-]{8,}")

TELEGRAM_BOT_TOKEN = re.compile(r"(?<![\w:-])\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")

_WORD = r"(?!(?:is|l[àa])\b)[^\s:=,;\"'`\[\]<>(){}]*[^\s:=,;.!?\"'`\[\]<>(){}]"
SENTENCE_PASSWORD = re.compile(
    r"(?P<head>\b(?:m[ậa]t\s+kh[ẩa]u|password|passwd|pwd|pass(?=\s+c[ủu]a\b))(?:\s+(?:m[ớo]i|new))?"
    r"(?:\s+(?:for|of|c[ủu]a|cho)\b(?:\s+" + _WORD + r"){1,4}"
    r"|\s+(?:wi-?fi|wlan|router|account|user|login|t[àa]i\s+kho[ảa]n)\b(?:\s+" + _WORD + r"){0,2})?"
    r"\s*(?::|=|\bl[àa]\b|\bis\b)\s*)"
    r"(?P<value>[^\s\"'`,;]{6,})",
    re.IGNORECASE,
)
TRAILING = ".!?:)]}>"
_PLACEHOLDER = (
    re.compile(
        r"x{3,}|\*{2,}|\.{3}|\u2026|^<.*>$|your|example|sample|placeholder|change[_-]?me|dummy|fake|mock|test|redacted"
        r"|^(.)\1+$|^(?:admin|root|guest|minioadmin)$|\$[{(A-Za-z_]|[{}]|%\(|^%[sdr]$|<%|^!|process\.env|os\.environ"
        r"|^\[secret:",
        re.I,
    ),
    re.compile(r"^(?:/|\./|\.\./|~/)|://", re.I),
    re.compile(r"^[A-Za-z_]+(?:\.[A-Za-z_]+)+$|[(\[]$"),
)


def sentence_password(match: re.Match) -> str | None:
    value = match["value"].rstrip(TRAILING)
    if len(value) < 6 or any(pattern.search(value) for pattern in _PLACEHOLDER):
        return None
    if value.isalpha() and not re.search(r"[a-z][A-Z]", value):
        return None
    if value.isdigit() and len(value) < 8:
        return None
    return value


# Starts at a run of scheme characters, not ``\b``, so a long ``x.x.x`` without ``://`` is read once, not per letter
URI_PASSWORD = re.compile(
    r"(?P<head>(?<![A-Za-z0-9+.-])[0-9+.-]*[A-Za-z][A-Za-z0-9+.-]*://[^:/@\s]*:)(?!\[secret:)(?P<value>[^@\s/]+)@"
)

PROVIDER_KEYS = (
    ("anthropic_key", ANTHROPIC_KEY),
    ("openai_key", OPENAI_KEY),
    ("aws_key_id", AWS_ACCESS_KEY_ID),
    ("slack_token", SLACK_TOKEN),
    ("google_api_key", GOOGLE_API_KEY),
    ("google_oauth_token", GOOGLE_OAUTH_TOKEN),
    ("stripe_key", STRIPE_KEY),
    ("gitlab_token", GITLAB_TOKEN),
    ("hugging_face_token", HUGGING_FACE_TOKEN),
    ("npm_token", NPM_TOKEN),
    ("telegram_bot_token", TELEGRAM_BOT_TOKEN),
    ("github_token", GITHUB_TOKEN),
    ("hub_token", HUB_TOKEN),
)
