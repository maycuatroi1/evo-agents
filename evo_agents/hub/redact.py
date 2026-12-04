"""Secrets out of what leaves this machine: every string that looks like a credential becomes ``***``.

``redact`` and ``redact_data`` clean the digest of a Claude Code session (``evo_agents.hub.sessions.digest``) before the Stop
hook of the evo-hub plugin sends it to the hub. In this order:

1. the values the caller names, such as this machine's hub token, in each form a text may hold them: as they are,
   URL-encoded and URL-decoded (a caller names each line of a value of several lines too, as the worker does);
2. a private key in PEM, from its BEGIN line to its END line, or to the end of the text when it was cut before that;
3. what the hub's log removes (``evo_agents.hub.log.scrub``): the values registered there, which on a worker are the
   leases its runs hold, each long line of one that spans lines, the password of a URI and of ``password=`` (git's credential helper prints a git lease that
   way), hub tokens, web sessions and worker tokens (``evh_``, ``evs_``, ``evw_``), worker pairing codes, GitHub
   tokens of every kind, Bearer credentials, the signature and keys of an S3 request, and credential query parameters;
4. SECRET_PATTERNS: Anthropic keys (API keys and OAuth tokens), OpenAI keys, AWS access key ids, Slack tokens, Google
   API keys and OAuth access tokens, Stripe live keys, GitLab, Hugging Face and npm tokens, Basic credentials of an
   Authorization header, and the value of a variable or key whose name says it holds a secret, unless an earlier
   step replaced it already. That last one is how the value of a lease shows in a session: ``evo-agents worker env``
   prints a lease of kind env as ``export NAME='value'``, and the environment of a run as ``GITHUB_TOKEN=...``; it
   also takes an AWS secret key (``AWS_SECRET_ACCESS_KEY=``, ``aws_secret_access_key =``) and keys such as ``"client_secret": "..."``;
   Telegram bot tokens (``<bot id>:<35 characters>``); and a password written in a sentence, in Vietnamese or English,
   with or without marks, after ``:``, ``=``, ``là`` or ``is`` (``mật khẩu là ...``, ``password is ...``), unless
   what follows is a placeholder, a word or a short number (``evo_agents.secret_patterns.sentence_password``).

It errs on the side of removing: a value that only looks like a secret goes too. The PEM and key patterns are shared
with the knowledge graph (``evo_agents.secret_patterns``). Standard library only: the hook runs on a core install.
"""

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

# Names of variables and keys that hold a secret: an environment variable in upper case with one of these words in
# it, or a key in any case that ends with one.
MIN_NAMED_LENGTH = 6  # the shortest value after a label (_NAMED) once the punctuation that ends a sentence is cut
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
    # Anthropic: API keys (sk-ant-api03-), OAuth tokens (sk-ant-oat01-), admin keys
    (ANTHROPIC_KEY, r"\g<head>" + MASK),
    # OpenAI: sk-, sk-proj-, sk-svcacct-, sk-admin- and a long tail
    (OPENAI_KEY, r"\g<head>" + MASK),
    # AWS access key ids: long-term (AKIA), temporary (ASIA) and the others of the family
    (AWS_ACCESS_KEY_ID, MASK),
    # Slack tokens: bot, user, app, refresh, app-level
    (SLACK_TOKEN, r"\g<head>" + MASK),
    # Google API keys and OAuth access tokens
    (GOOGLE_API_KEY, MASK),
    (GOOGLE_OAUTH_TOKEN, r"\g<head>" + MASK),
    # Stripe secret and restricted keys, GitLab, Hugging Face and npm tokens
    (STRIPE_KEY, r"\g<head>" + MASK),
    (GITLAB_TOKEN, r"\g<head>" + MASK),
    (HUGGING_FACE_TOKEN, r"\g<head>" + MASK),
    (NPM_TOKEN, r"\g<head>" + MASK),
    # Telegram bot tokens: the bot's id, a colon, 35 characters
    (TELEGRAM_BOT_TOKEN, MASK),
    # Basic credentials of an Authorization header
    (re.compile(r"(?P<head>\bAuthorization\s*:\s*Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE), r"\g<head>" + MASK),
    # The value of a variable or key named as a secret
    (_NAMED, lambda found: _after_label(found)),
)


def _forms(value: str) -> set[str]:
    """``value`` as a text may hold it: as it is, URL-encoded, and URL-decoded."""
    forms = {value, quote(value, safe="")}
    decoded = unquote(value)
    if decoded != value:
        forms.add(decoded)
    return {form for form in forms if len(form) >= MIN_SECRET_LENGTH}


def _sentence_password(found: re.Match) -> str:
    """The password a sentence gives, as ``mật khẩu là ...``, replaced by ``***``; a word, a number or a placeholder
    after those words stays."""
    value = sentence_password(found)
    if value is None:
        return found[0]
    return found["head"] + MASK + found["value"][len(value) :]


def _after_label(found: re.Match) -> str:
    """The value after a label replaced by ``***``, the punctuation that ends the sentence left after the mask."""
    value = found[0][len(found["head"]) :].rstrip(TRAILING)
    if len(value) < MIN_NAMED_LENGTH:  # punctuation made up the length: no value
        return found[0]
    return found["head"] + MASK + found[0][len(found["head"]) + len(value) :]


def _pem(found: re.Match) -> str:
    kind = found["kind"]
    return f"-----BEGIN {kind}PRIVATE KEY-----{MASK}-----END {kind}PRIVATE KEY-----"


def secret_forms(values: Iterable[str | None]) -> list[str]:
    """The forms of ``values`` to replace, longest first, so a value inside another goes with it."""
    forms = set()
    for value in values:
        if isinstance(value, str) and len(value) >= MIN_SECRET_LENGTH:
            forms |= _forms(value)
    return sorted(forms, key=len, reverse=True)


def redact(text: str, values: Iterable[str | None] = ()) -> str:
    """``text`` with ``values`` and everything that looks like a secret replaced by ``***``."""
    return _redact(text, secret_forms(values))


def _redact(text: str, forms: list[str]) -> str:
    for form in forms:
        if form in text:
            text = text.replace(form, MASK)
    text = scrub(PEM_PRIVATE_KEY.sub(_pem, text))
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return SENTENCE_PASSWORD.sub(_sentence_password, text)


# The value after a label that a chat message gives whole: Bearer and Basic credentials of an Authorization header
_AFTER_HEAD = (
    re.compile(r"(?P<head>\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"(?P<head>\bAuthorization\s*:\s*Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE),
    _NAMED,
)


def secret_spans(text: str) -> list[tuple[int, int]]:
    """The spans of ``text`` that hold a value ``redact`` masks, each whole as one would use it, in order and apart: a
    private key in PEM with its BEGIN and END lines, a provider's key or token with its prefix, the password of a URI,
    the value after a label (``NAME=``, ``"token":``, Bearer) and a password written in a sentence. What ``redact``
    masks besides (a value registered with the log, a pairing code, a credential query parameter) has no span here."""
    found = [match.span() for match in PEM_PRIVATE_KEY.finditer(text)]
    found += [match.span() for _, pattern in PROVIDER_KEYS for match in pattern.finditer(text)]
    found += [match.span("value") for match in URI_PASSWORD.finditer(text)]
    for pattern in _AFTER_HEAD:
        for match in pattern.finditer(text):
            value = text[match.end("head") : match.end()].rstrip(TRAILING)
            if len(value) >= MIN_NAMED_LENGTH:  # a value of punctuation alone is none
                found.append((match.end("head"), match.end("head") + len(value)))
    for match in SENTENCE_PASSWORD.finditer(text):
        value = sentence_password(match)
        if value is not None:
            found.append((match.start("value"), match.start("value") + len(value)))
    spans: list[tuple[int, int]] = []
    for start, end in sorted(found, key=lambda span: (span[0], -span[1])):
        if spans and start < spans[-1][1]:  # inside or across one taken already: the longer, earlier one stays
            continue
        spans.append((start, end))
    return spans


def redact_data(value, values: Iterable[str | None] = ()):
    """``value`` (JSON data) with every string in it, keys included, redacted as ``redact`` does."""
    return _redact_data(value, secret_forms(values))


def _redact_data(value, forms: list[str]):
    if isinstance(value, str):
        return _redact(value, forms)
    if isinstance(value, dict):
        return {_redact(str(key), forms): _redact_data(item, forms) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_data(item, forms) for item in value]
    return value
