"""Credentials as the hub models them: secrets, the leases a run gets of them, and the rules both ends check.

Standard library only, so the api and the worker daemon share it; docs/credentials.md describes the design."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from urllib.parse import urlsplit

SECRET_KINDS = ("env", "git", "forge")
LEASED_KINDS = ("env", "git")
TEST_ENVIRONMENT = "test"
SECRET_ENVIRONMENTS = (TEST_ENVIRONMENT,)
FORGE_KIND = "forge"
PROVIDER_KIND = "provider"
PROVIDERS = ("secret", "github-app")
HUB_KIND = "hub"
RUN_ACCESS = "run-access"
HUB_TOKEN_ENV = "EVO_HUB_TOKEN"
HUB_URL_ENV = "EVO_HUB_URL"
KG_RUN = "kg-run"
RUN_REACH_GROUPS = ("agents", "workers", "curator", "releases", "answers", "runs")

ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
# Variables a secret may not set: they steer the shell, the daemon, git or the interpreter rather than the agent.
DENIED_ENV = frozenset({"PATH", "HOME", "SHELL", "USER", "TMPDIR", "SSH_AUTH_SOCK"})
DENIED_ENV_PREFIXES = ("EVO_", "GIT_", "LD_", "DYLD_", "PYTHON")

GITHUB_HOST = "github.com"
GITHUB_PERMISSIONS = {"contents": "write", "metadata": "read"}
GITHUB_READ_PERMISSIONS = {"contents": "read", "metadata": "read"}
# GitHub refuses a push that creates or updates a file of .github/workflows without it.
GITHUB_WORKFLOW_PERMISSIONS = {"workflows": "write"}
# The agent opens its pull request with the run's token, which GitHub refuses without it.
GITHUB_PULL_REQUEST_PERMISSIONS = {"pull_requests": "write"}
GITHUB_ISSUE_PERMISSIONS = {"issues": "write"}
# GitHub answers 403 to a token without them when the agent reads its pull request's checks.
GITHUB_CI_READ_PERMISSIONS = {"checks": "read", "actions": "read", "statuses": "read"}
READ_ONLY_KINDS = ("review", "judge", "author", "replay", "history", "probe")
NO_WORKFLOW_KINDS = ("release",)
NO_PULL_REQUEST_KINDS = ("release",)
RELEASE_ENV_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")


def github_permissions(run_kind: str) -> dict[str, str]:
    return dict(GITHUB_READ_PERMISSIONS if run_kind in READ_ONLY_KINDS else GITHUB_PERMISSIONS)


def github_workflows(run_kind: str) -> bool:
    return run_kind not in NO_WORKFLOW_KINDS


def github_pull_requests(run_kind: str) -> bool:
    return run_kind not in NO_PULL_REQUEST_KINDS


GITHUB_TOKEN_REFRESH_SECONDS = 600

MAX_SECRET_BYTES = 16384
MAX_SECRETS_PER_OWNER = 1000
MAX_SECRET_NAME_CHARS = 64
SECRET_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
DEFAULT_GIT_USERNAME = "oauth2"  # what GitLab takes with a project or personal access token as password

_SCP_ORIGIN = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")

DISPATCH_FROM = ("any", "web")
DispatchedVia = Literal["machine", "web", "schedule", "release"]
DISPATCHED_VIA: tuple[str, ...] = get_args(DispatchedVia)


def dispatch_credential(credential_kind: str) -> str:
    return "web" if credential_kind == "web" else "machine"


def env_name_refusal(name: str) -> str | None:
    if not ENV_NAME.fullmatch(name or ""):
        return f"{name!r} is not a variable name: upper case letters, digits and _, not starting with a digit"
    if name in DENIED_ENV or name.startswith(DENIED_ENV_PREFIXES):
        return f"{name} steers the shell, git or the worker and cannot be set from a secret"
    return None


def normalize_origin(origin: str) -> str:
    text = (origin or "").strip()
    scp = _SCP_ORIGIN.match(text) if "://" not in text else None
    if scp:
        host, path = scp.group(1), scp.group(2)
        port = ""
    else:
        parts = urlsplit(text)
        if parts.scheme not in ("https", "http", "ssh", "git+ssh") or not parts.hostname:
            return text.rstrip("/")
        host, path = parts.hostname, parts.path
        # The port of an https origin is part of where it is; the port of SSH says nothing about the https one.
        port = f":{parts.port}" if parts.port and parts.scheme in ("https", "http") else ""
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    return f"https://{host.lower()}{port}/{path}".rstrip("/")


def is_ssh_origin(origin: str) -> bool:
    text = (origin or "").strip()
    return text.startswith(("ssh://", "git+ssh://")) or ("://" not in text and bool(_SCP_ORIGIN.match(text)))


def matches(url_prefix: str, origin: str) -> bool:
    prefix = normalize_origin(url_prefix)
    target = normalize_origin(origin)
    if not prefix.startswith("https://") or not target.startswith("https://"):
        return False
    return target == prefix or target.startswith(prefix + "/")


def github_repo(origin: str) -> tuple[str, str] | None:
    url = urlsplit(normalize_origin(origin))
    if url.hostname != GITHUB_HOST:
        return None
    parts = url.path.strip("/").split("/")
    return (parts[0], parts[1]) if len(parts) == 2 and all(parts) else None


def agent_lease_name(handle: str, name: str) -> str:
    return f"@{handle}:{name}"


@dataclass(frozen=True)
class Lease:
    id: int
    kind: str
    provider: str
    name: str = ""
    env_var: str | None = None
    url_prefix: str | None = None
    username: str | None = None
    value: str = field(default="", repr=False)
    expires_at: datetime | None = None
    base_url: str | None = None
    model: str | None = None
    api_format: str | None = None

    @property
    def is_env(self) -> bool:
        return self.kind == "env"

    @property
    def is_git(self) -> bool:
        return self.kind == "git"

    def __repr__(self) -> str:
        target = self.env_var if self.is_env else self.url_prefix
        return (
            f"Lease(id={self.id}, kind={self.kind!r}, provider={self.provider!r}, name={self.name!r}, "
            f"target={target!r}, expires_at={self.expires_at.isoformat() if self.expires_at else None})"
        )

    __str__ = __repr__

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "provider": self.provider,
            "name": self.name,
            "env_var": self.env_var,
            "url_prefix": self.url_prefix,
            "username": self.username,
            "value": self.value,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            **(
                {"base_url": self.base_url, "model": self.model, "api_format": self.api_format} if self.base_url else {}
            ),
        }

    @classmethod
    def from_json(cls, data: dict) -> Lease:
        expires = data.get("expires_at")
        return cls(
            id=int(data["id"]),
            kind=str(data["kind"]),
            provider=str(data.get("provider") or "secret"),
            name=str(data.get("name") or ""),
            env_var=data.get("env_var"),
            url_prefix=data.get("url_prefix"),
            username=data.get("username"),
            value=str(data.get("value") or ""),
            expires_at=datetime.fromisoformat(expires) if expires else None,
            base_url=data.get("base_url"),
            model=data.get("model"),
            api_format=data.get("api_format"),
        )

    def seconds_left(self, now: datetime) -> float | None:
        return None if self.expires_at is None else (self.expires_at - now).total_seconds()

    def needs_refresh(self, now: datetime) -> bool:
        left = self.seconds_left(now)
        return self.provider == "github-app" and left is not None and left < GITHUB_TOKEN_REFRESH_SECONDS
