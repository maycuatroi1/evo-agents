"""Failures that are the remote's or the model's, not the run's, read from the line of a failure by the worker and
the hub alike. Standard library only: the worker reads it too."""

from __future__ import annotations

import re

REMOTE_UNAVAILABLE = "remote_unavailable"
MODEL_REFUSAL = "model_refusal"
REMOTE_REFINED = (None, "checkout", "credentials", "push_declined", "network", "environment")
REFUSAL_REFINED = (None, "runtime")

# What git prints when the remote cannot be reached, by kind; the first kind that matches wins.
_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "tls",
        re.compile(
            r"SSL certificate problem|server certificate verification failed|certificate has expired"
            r"|certificate verify failed|gnutls_handshake\(\) failed|SSL_connect|SSL routines"
            r"|no alternative certificate subject name matches",
            re.IGNORECASE,
        ),
    ),
    (
        "dns",
        re.compile(
            r"Could not resolve host|Could not resolve hostname|Name or service not known"
            r"|Temporary failure in name resolution|nodename nor servname provided|No address associated with hostname",
            re.IGNORECASE,
        ),
    ),
    ("route", re.compile(r"No route to host|Network is unreachable", re.IGNORECASE)),
    (
        "timeout",
        re.compile(
            r"Connection timed out|Operation timed out|Timeout was reached|timed out after \d+ milliseconds",
            re.IGNORECASE,
        ),
    ),
    ("refused", re.compile(r"Connection refused", re.IGNORECASE)),
    (
        "other",
        re.compile(
            r"Could not connect to server|Couldn't connect to server|Connection reset by peer"
            r"|returned error: 50[234]\b",
            re.IGNORECASE,
        ),
    ),
)
_HOSTS = (
    re.compile(r"Could not resolve host: ([A-Za-z0-9._-]+)"),
    re.compile(r"Could not resolve hostname ([A-Za-z0-9._-]+)"),
    re.compile(r"connect to host ([A-Za-z0-9._-]+) port"),
    re.compile(r"Failed to connect to ([A-Za-z0-9._-]+) port"),
    re.compile(r"unable to access '([^']+)'"),
)
HOST_OF_URL = r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://)?(?:[^@/]*@)?([^/:]+)"
_HOST_OF_URL = re.compile(HOST_OF_URL)
_MARK = re.compile(r"remote ([A-Za-z0-9._-]+) unavailable \((tls|dns|route|timeout|refused|other)\)")
_REFUSAL = re.compile(
    r"safeguards flagged|violates? (?:our|the|Anthropic's) Usage Polic|stop_reason\W+refusal"
    r"|unable to respond to this request",
    re.IGNORECASE,
)


def host_of(url: str) -> str | None:
    url = url.strip()
    if not url or url.startswith(("/", ".", "file:")):
        return None
    found = _HOST_OF_URL.match(url)
    return found.group(1).lower() if found and found.group(1) else None


def remote_failure(text: str) -> tuple[str, str] | None:
    if not text:
        return None
    mark = _MARK.search(text)
    if mark:
        return mark.group(1).lower(), mark.group(2)
    kind = next((name for name, pattern in _KINDS if pattern.search(text)), None)
    if kind is None:
        return None
    for pattern in _HOSTS:
        found = pattern.search(text)
        if found:
            host = found.group(1) if pattern is not _HOSTS[-1] else host_of(found.group(1))
            if host:
                return host.lower(), kind
    return None


def marked(text: str, host: str, kind: str) -> str:
    mark = f"remote {host} unavailable ({kind})"
    return text if mark in text else f"{text}; {mark}"


def refused(text: str | None) -> bool:
    return bool(text) and _REFUSAL.search(text or "") is not None


def refine(cause: str | None, error: str | None) -> str | None:
    if error and cause in REMOTE_REFINED and remote_failure(error) is not None:
        return REMOTE_UNAVAILABLE
    if error and cause in REFUSAL_REFINED and refused(error):
        return MODEL_REFUSAL
    return cause
