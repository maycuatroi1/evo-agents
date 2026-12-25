"""Logging for the hub server: one JSON object per line on stderr, with secrets masked when a record is formatted, so
a library that logs a DSN or a token is covered too. Standard library only: the CLI configures logging early."""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
from collections import Counter
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from evo_agents.secret_patterns import GITHUB_TOKEN, HUB_TOKEN, URI_PASSWORD

MASK = "***"
MIN_SECRET_LENGTH = 3  # shorter values would mask ordinary words; DSN passwords are never that short in use
MIN_LINE_LENGTH = 16

_secrets: Counter[str] = Counter()
_secrets_lock = threading.Lock()

QUERY_SECRETS = (
    "code",
    "state",
    "code_verifier",
    "access_token",
    "refresh_token",
    "token",
    "client_secret",
    "X-Amz-Signature",
    "X-Amz-Credential",
    "X-Amz-Security-Token",
)

_PATTERNS = (
    (URI_PASSWORD, r"\g<head>" + MASK + "@"),
    (re.compile(r"(?P<head>\bpassword\s*=\s*)(?!\[secret:)(?:'(?:[^'\\]|\\.)*'|[^\s&]+)", re.I), r"\g<head>" + MASK),
    (HUB_TOKEN, r"\g<head>" + MASK),
    (re.compile(r"(?<![A-Za-z0-9_-])[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}(?![A-Za-z0-9_-])"), MASK),
    (GITHUB_TOKEN, r"\g<head>" + MASK),
    (re.compile(r"(?P<head>\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE), r"\g<head>" + MASK),
    (re.compile(r"(?P<head>\bSignature(?:=|:\s*))[0-9A-Fa-f]{16,}"), r"\g<head>" + MASK),
    (re.compile(r"(?P<head>\bCredential=)[A-Za-z0-9]+"), r"\g<head>" + MASK),
    (re.compile(r"(?P<head>\bX-Amz-Security-Token=)[^&\s\"']+", re.IGNORECASE), r"\g<head>" + MASK),
    (
        re.compile(
            r"(?P<head>(?:[?&]|&amp;)(?:" + "|".join(map(re.escape, QUERY_SECRETS)) + r")=)(?!\[secret:)[^&#\s\"'<>]+",
            re.I,
        ),
        r"\g<head>" + MASK,
    ),
)

_SLASH = r"(?:\\?/|%2[Ff])"
_HOOK_PATHS_PAST_PLUGIN = (
    re.compile(r"(?P<head>\A(?:[A-Z]+ |https?://[^/]+)?/+v1/+hooks/+(?:[^/]+/+)?).+", re.S),
    re.compile(
        rf"(?P<head>{_SLASH}v1{_SLASH}+hooks{_SLASH}+(?:[^\s\"'<>\\/%]+{_SLASH}+)?)(?:\\/|[^\s\"'<>\\])+",
    ),
)

QUIET_LOGGERS = {
    "alembic.runtime.plugins": logging.WARNING,
    # httpx logs every outbound URL, query string included, at INFO.
    "httpx": logging.WARNING,
    "httpcore": logging.WARNING,
    "httpx2": logging.WARNING,
    "httpcore2": logging.WARNING,
    # boto3 at debug level logs every request with its headers and body; the blob store logs its own lines.
    "boto3": logging.WARNING,
    "botocore": logging.WARNING,
    "s3transfer": logging.WARNING,
    "urllib3": logging.WARNING,
    "mcp.server.streamable_http": logging.WARNING,
}

_RECORD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "color_message"}


def _forms(value: str) -> set[str]:
    forms = {value, quote(value, safe="")}
    decoded = unquote(value)
    if decoded != value and len(decoded) >= MIN_SECRET_LENGTH:
        forms.add(decoded)
    return forms


def registered_forms(value: str) -> set[str]:
    forms = _forms(value)
    for line in value_lines(value):
        forms |= _forms(line)
    return forms


def value_lines(value: str) -> list[str]:
    lines = (line.strip() for line in value.splitlines())
    return [line for line in lines if len(line) >= MIN_LINE_LENGTH and line != value and not line.startswith("-----")]


def register_secret(value: str | None) -> None:
    if not value or len(value) < MIN_SECRET_LENGTH:
        return
    with _secrets_lock:
        for form in registered_forms(value):
            _secrets[form] += 1


def unregister_secret(value: str | None) -> None:
    if not value or len(value) < MIN_SECRET_LENGTH:
        return
    with _secrets_lock:
        for form in registered_forms(value):
            if _secrets[form] > 1:
                _secrets[form] -= 1
            else:
                _secrets.pop(form, None)


def scrub(text: str) -> str:
    with _secrets_lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, MASK)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def scrub_log(text: str) -> str:
    for pattern in _HOOK_PATHS_PAST_PLUGIN:
        text = pattern.sub(r"\g<head>" + MASK, text)
    return scrub(text)


def scrub_data(value):
    if isinstance(value, str):
        return scrub_log(value)
    if isinstance(value, bool | int | float) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): scrub_data(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [scrub_data(v) for v in value]
    return scrub_log(str(value))


def dsn_password(dsn: str) -> str | None:
    if "://" in dsn:
        parts = urlsplit(dsn)
        userinfo = parts.netloc.rpartition("@")[0]
        if ":" in userinfo:
            return userinfo.split(":", 1)[1] or None
        for key, value in parse_qsl(parts.query):
            if key == "password":
                return value or None
        return None
    match = re.search(r"\bpassword\s*=\s*('(?:[^'\\]|\\.)*'|\S+)", dsn)
    if not match:
        return None
    value = match.group(1)
    if value.startswith("'"):
        value = re.sub(r"\\(.)", r"\1", value[1:-1])
    return value or None


def redact_dsn(dsn: str) -> str:
    if "://" in dsn:
        parts = urlsplit(dsn)
        userinfo, at, hostinfo = parts.netloc.rpartition("@")
        if ":" in userinfo:
            userinfo = userinfo.split(":", 1)[0] + ":" + MASK
        query = parts.query
        if query:
            pairs = [(k, MASK if k == "password" else v) for k, v in parse_qsl(query, keep_blank_values=True)]
            query = urlencode(pairs, safe="*")
        return urlunsplit((parts.scheme, userinfo + at + hostinfo, parts.path, query, parts.fragment))
    return re.sub(r"(\bpassword\s*=\s*)('(?:[^'\\]|\\.)*'|\S+)", r"\g<1>" + MASK, dsn)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": scrub_log(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key not in _RECORD_ATTRS and not key.startswith("_") and key not in entry:
                entry[key] = scrub_data(value)
        if record.exc_info:
            entry["exc"] = scrub_log(self.formatException(record.exc_info))
        if record.stack_info:
            entry["stack"] = scrub_log(self.formatStack(record.stack_info))
        return json.dumps(entry, ensure_ascii=False, default=str)


class _HubHandler(logging.StreamHandler):
    pass


def configure_logging(level: str | int = "INFO", stream=None, files=None) -> None:
    from evo_agents.hub.log_files import FileHandler

    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, _HubHandler | FileHandler):
            root.removeHandler(handler)
            if isinstance(handler, FileHandler):
                handler.close()
    handler = _HubHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    if files is not None:
        written = FileHandler(files)
        written.setFormatter(JsonFormatter())
        root.addHandler(written)
    root.setLevel(level.upper() if isinstance(level, str) else level)
    for name, quiet in QUIET_LOGGERS.items():
        logging.getLogger(name).setLevel(quiet)
    logging.captureWarnings(True)
