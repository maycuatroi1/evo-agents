"""Patterns that find secrets in text, shared by the hub and the knowledge graph.

The hub masks what they match with ``***``: in a session digest before the Stop hook of the evo-hub plugin sends it
(``evo_agents.hub.redact``) and in every log line it writes (``evo_agents.hub.log``). The git connector of the
knowledge graph replaces it with a marker naming its kind before a file enters the corpus (``evo_agents.kg.redact``).
A password written in a sentence ("mật khẩu là ...", "password is ...") is found by ``SENTENCE_PASSWORD`` and
kept apart from a placeholder or a plain word by ``is_sentence_password``.
A pattern names the part a mask keeps, such as a token's prefix, as group ``head``; ``PROVIDER_KEYS`` names the kind of
each key format.

Standard library only, and outside ``evo_agents.hub``: the hook, the hub's logging and the knowledge graph all run on
a core install, and ``evo_agents.kg`` may not import ``evo_agents.hub``.
"""

from __future__ import annotations

import re

# A private key in PEM, from its BEGIN line to its END line, or to the end of the text when it was cut before that.
PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?P<kind>[A-Z0-9 ]*?)PRIVATE KEY-----(?:[\s\S]*?-----END (?P=kind)PRIVATE KEY-----|[\s\S]*\Z)"
)

# Key formats of providers
ANTHROPIC_KEY = re.compile(r"\b(?P<head>sk-ant-)[A-Za-z0-9_-]{8,}")  # API keys (sk-ant-api03-), OAuth (sk-ant-oat01-)
OPENAI_KEY = re.compile(r"\b(?P<head>sk-)(?!ant-)[A-Za-z0-9_-]{20,}")  # sk-, sk-proj-, sk-svcacct-, sk-admin-
AWS_ACCESS_KEY_ID = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|A3T[A-Z0-9])[A-Z0-9]{16}\b")  # long-term and temporary
SLACK_TOKEN = re.compile(r"\b(?P<head>xox[abposr]-|xapp-)[A-Za-z0-9-]{10,}")  # bot, user, refresh; app-level (xapp-)
GOOGLE_API_KEY = re.compile(r"\bAIza[0-9A-Za-z_-]{35}")
GOOGLE_OAUTH_TOKEN = re.compile(r"\b(?P<head>ya29\.)[A-Za-z0-9_-]{20,}")  # OAuth access tokens
STRIPE_KEY = re.compile(r"\b(?P<head>[sr]k_live_)[A-Za-z0-9]{16,}")  # secret (sk_live_) and restricted (rk_live_) keys
GITLAB_TOKEN = re.compile(r"\b(?P<head>glpat-)[A-Za-z0-9_-]{20,}")  # personal access tokens
HUGGING_FACE_TOKEN = re.compile(r"\b(?P<head>hf_)[A-Za-z0-9]{30,}")
NPM_TOKEN = re.compile(r"\b(?P<head>npm_)[A-Za-z0-9]{30,}")
GITHUB_TOKEN = re.compile(r"\b(?P<head>gh[opsur]_|github_pat_)[A-Za-z0-9_]{16,}")  # every kind of GitHub token
# hub, web, worker, run, signal ingest, invite, join, app session, app secret and webhook secret tokens
HUB_TOKEN = re.compile(r"\b(?P<head>ev[hswrinjakx]_)[A-Za-z0-9_-]{8,}")

# A Telegram bot token: the bot's numeric id, a colon, 35 characters
TELEGRAM_BOT_TOKEN = re.compile(r"(?<![\w:-])\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")

# A password written in a sentence, in Vietnamese (with or without marks) or English, after ``:``, ``=``, ``là`` or
# ``is``; the value is group ``value``, up to the next space, quote or comma. Between the label and the verb may come
# what the password is for: a linking word and up to four words ("password for northwind is", "mật khẩu của tài
# khoản X là"), or one noun of a short list ("mật khẩu wifi:"). ``pass`` counts as a label only before ``của``.
_WORD = r"(?!(?:is|l[àa])\b)[^\s:=,;\"'`\[\]<>(){}]*[^\s:=,;.!?\"'`\[\]<>(){}]"  # not the verb itself
SENTENCE_PASSWORD = re.compile(
    r"(?P<head>\b(?:m[ậa]t\s+kh[ẩa]u|password|passwd|pwd|pass(?=\s+c[ủu]a\b))(?:\s+(?:m[ớo]i|new))?"
    r"(?:\s+(?:for|of|c[ủu]a|cho)\b(?:\s+" + _WORD + r"){1,4}"
    r"|\s+(?:wi-?fi|wlan|router|account|user|login|t[àa]i\s+kho[ảa]n)\b)?"
    r"\s*(?::|=|\bl[àa]\b|\bis\b)\s*)"
    r"(?P<value>[^\s\"'`,;]{6,})",
    re.IGNORECASE,
)
TRAILING = ".!?:)]}>"  # punctuation that ends a sentence, not a password
_PLACEHOLDER = (
    # a placeholder, a value made up for a test, one character repeated, a reference to a secret
    re.compile(
        r"x{3,}|\*{2,}|\.{3}|\u2026|^<.*>$|your|example|sample|placeholder|change[_-]?me|dummy|fake|mock|test|redacted"
        r"|^(.)\1+$|^(?:admin|root|guest|minioadmin)$|\$[{(A-Za-z_]|[{}]|%\(|^%[sdr]$|<%|^!|process\.env|os\.environ"
        r"|^\[secret:",
        re.I,
    ),
    # a path or a URL
    re.compile(r"^(?:/|\./|\.\./|~/)|://", re.I),
    # an expression of code: an attribute chain, a call or an index opened
    re.compile(r"^[A-Za-z_]+(?:\.[A-Za-z_]+)+$|[(\[]$"),
)


def sentence_password(match: re.Match) -> str | None:
    """The password ``SENTENCE_PASSWORD`` found in ``match``, trailing sentence punctuation left out; None when what
    follows the words is not one: a placeholder, a word (letters alone), a number."""
    value = match["value"].rstrip(TRAILING)
    if len(value) < 6 or any(pattern.search(value) for pattern in _PLACEHOLDER):
        return None
    if value.isalpha() and not re.search(r"[a-z][A-Z]", value):  # a word of the sentence
        return None
    if value.isdigit() and len(value) < 8:  # a number, a year, a count
        return None
    return value


# The password of a URI, scheme://user:password@host, any scheme, unless it is a reference to a hub secret. The match
# starts where a run of scheme characters starts and skips the digits and marks before its first letter, so each run
# is read once: with ``\b`` a long ``x.x.x`` or ``a-a-a`` without ``://`` was read again from every letter, a second
# for 40,000 characters. ``head`` may hold those leading characters; the value is the same.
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
