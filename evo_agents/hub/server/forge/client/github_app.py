"""The hub's GitHub App: installation tokens for the repos of a run."""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from evo_agents.hub.config.core import LOGIN, ConfigError, HubConfig
from evo_agents.hub.config.sections import CURATOR_APP_VARIABLES, GITHUB_APP_VARIABLES
from evo_agents.hub.credentials.core import (
    GITHUB_CI_READ_PERMISSIONS,
    GITHUB_ISSUE_PERMISSIONS,
    GITHUB_PERMISSIONS,
    GITHUB_PULL_REQUEST_PERMISSIONS,
    GITHUB_WORKFLOW_PERMISSIONS,
)
from evo_agents.hub.server.forge.client.github import GitHubClient
from evo_agents.hub.server.forge.models.github import (
    API_HEADERS,
    GitHubRateLimited,
    GitHubRefused,
    GitHubUnavailable,
)

JWT_BACKDATE_SECONDS = 60  # iat this far back, for a hub clock ahead of GitHub's
JWT_LIFETIME_SECONDS = 9 * 60  # exp this far ahead; GitHub refuses a JWT ending more than 10 minutes from its now
JWT_HEADER = {"alg": "RS256", "typ": "JWT"}
INSTALLATION_CACHE_SECONDS = 600
PERMISSION_CACHE_SECONDS = 300
KEPT_TOKEN_MARGIN_SECONDS = 300
MAX_LIMIT_PAUSE_SECONDS = 3600
NO_HINT_PAUSE_SECONDS = 60
PUSH_PERMISSIONS = frozenset({"write", "maintain", "admin"})
PERMISSIONS_TEXT = ", ".join(f"{name}: {level}" for name, level in GITHUB_PERMISSIONS.items())

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Installation:
    id: int
    account: str
    permissions: tuple[tuple[str, str], ...] = field(default=(), compare=False)

    def holds(self, permissions: dict[str, str]) -> bool:
        held = dict(self.permissions)
        return all(held.get(name) in (level, "write", "admin") for name, level in permissions.items())


@dataclass(frozen=True)
class InstallationToken:
    installation: Installation
    repositories: tuple[str, ...]
    permissions: dict[str, str]
    expires_at: datetime
    token: str = field(repr=False)

    @property
    def name(self) -> str:
        return f"github-app:{self.installation.account}"


@dataclass(frozen=True)
class AppTokens:
    tokens: list[InstallationToken]
    missing: dict[str, str]
    unanswered: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Pusher:
    login: str
    github_id: int | None = None


def not_installed(owner: str, repo: str) -> str:
    return f"the GitHub App is not installed on {owner}/{repo}"


def no_longer_installed(account: str) -> str:
    return f"the GitHub App is no longer installed on {account}"


def cannot_push(login: str, owner: str, repo: str, why: str) -> str:
    return f"{login} cannot push to {owner}/{repo} on GitHub: {why}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64_json(value: dict) -> str:
    return _b64(json.dumps(value, separators=(",", ":")).encode())


def _timestamp(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def _private_key(pem: str, name: str = GITHUB_APP_VARIABLES[1]) -> rsa.RSAPrivateKey:
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):  # TypeError: a key that wants a password
        raise ConfigError(name, f"{name} does not open as a private key without a password") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ConfigError(name, f"{name} must be an RSA key, as GitHub gives an App: its JWT is signed with RS256")
    return key


class GitHubApp(GitHubClient):
    def __init__(
        self,
        config: HubConfig,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        curator: bool = False,
    ):
        self.curator = curator
        self.variables = CURATOR_APP_VARIABLES if curator else GITHUB_APP_VARIABLES
        missing = config.curator_app_missing() if curator else config.github_app_missing()
        if missing:
            which = "the Curator's GitHub App" if curator else "the GitHub App"
            raise ValueError(f"{which} is not configured: {', '.join(missing)} not set")
        pem = config.curator_app_private_key if curator else config.github_app_private_key
        self._key = _private_key(pem, self.variables[1])
        app_id = config.curator_app_id if curator else config.github_app_id
        self._issuer: int | str = int(app_id) if app_id.isdigit() else app_id
        self._clock, self._now = clock, now
        self._installations: dict[tuple[str, str], tuple[float, Installation]] = {}
        self._pushers: dict[tuple[str, int | None, str, str], float] = {}
        self._kept: dict[tuple[int, str, tuple[tuple[str, str], ...]], InstallationToken] = {}
        self._limited_until = 0.0
        super().__init__(config, transport)

    @property
    def app_id(self) -> int | None:
        return self._issuer if isinstance(self._issuer, int) else None

    @classmethod
    def from_config(
        cls, config: HubConfig, transport: httpx.AsyncBaseTransport | None = None, *, curator: bool = False
    ) -> GitHubApp | None:
        missing = config.curator_app_missing() if curator else config.github_app_missing()
        return None if missing else cls(config, transport, curator=curator)

    def __repr__(self) -> str:
        return f"GitHubApp(issuer={self._issuer!r}{', curator' if self.curator else ''})"

    def app_jwt(self) -> str:
        now = int(self._now())
        claims = {"iat": now - JWT_BACKDATE_SECONDS, "exp": now + JWT_LIFETIME_SECONDS, "iss": self._issuer}
        signing_input = f"{_b64_json(JWT_HEADER)}.{_b64_json(claims)}"
        signature = self._key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{signing_input}.{_b64(signature)}"

    async def _call(self, method: str, url: str, doing: str, **kwargs) -> httpx.Response:
        try:
            response = await super()._call(method, url, doing, **kwargs)
        except GitHubRateLimited as exc:
            self._pause(exc)
            raise
        if response.status_code == 401:
            self._drop_kept((kwargs.get("headers") or {}).get("Authorization"))
        return response

    def _pause(self, exc: GitHubRateLimited) -> None:
        now = self._now()
        until = now + exc.retry_after if exc.retry_after is not None else exc.reset
        if until is None or until <= now:
            until = now + NO_HINT_PAUSE_SECONDS
        until = min(until, now + MAX_LIMIT_PAUSE_SECONDS)
        if until > self._limited_until:
            self._limited_until = until
            log.warning("github rate limit: polls pause", extra={"seconds": round(until - now)})

    def limited(self) -> bool:
        return self._limited_until > self._now()

    async def kept_token(self, installation: Installation, repo: str, permissions: dict[str, str]) -> InstallationToken:
        key = (installation.id, repo.lower(), tuple(sorted(permissions.items())))
        fresh_after = datetime.fromtimestamp(self._now(), UTC) + timedelta(seconds=KEPT_TOKEN_MARGIN_SECONDS)
        self._kept = {k: token for k, token in self._kept.items() if token.expires_at > fresh_after}
        found = self._kept.get(key)
        if found is None:
            found = self._kept[key] = await self.create_token(installation, [repo], permissions)
        return found

    def keeps(self, token: InstallationToken) -> bool:
        return any(found is token for found in self._kept.values())

    def _drop_kept(self, authorization: str | None) -> None:
        if authorization:
            self._kept = {k: t for k, t in self._kept.items() if f"Bearer {t.token}" != authorization}

    def _app_headers(self) -> dict:
        return {**API_HEADERS, "Authorization": f"Bearer {self.app_jwt()}"}

    def _refused_app(self, response: httpx.Response, doing: str) -> None:
        if response.status_code == 401:
            id_name, key_name = self.variables
            raise GitHubUnavailable(
                f"GitHub refused the hub's GitHub App while {doing}: {id_name} and {key_name} must be the App's ID "
                "and one of its private keys; an admin must fix the hub's configuration"
            )

    def _forget(self, installation_id: int) -> None:
        for key, (_, found) in list(self._installations.items()):
            if found.id == installation_id:
                del self._installations[key]
        self._kept = {key: token for key, token in self._kept.items() if key[0] != installation_id}

    async def installation(self, owner: str, repo: str) -> Installation | None:
        key = (owner.lower(), repo.lower())
        cached = self._installations.get(key)
        if cached is not None and cached[0] > self._clock():
            return cached[1]
        doing = f"finding the GitHub App's installation on {owner}/{repo}"
        url = f"{self.config.github_api_url}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/installation"
        response = await self._call("GET", url, doing, headers=self._app_headers())
        if response.status_code == 404:
            self._installations.pop(key, None)
            return None
        self._refused_app(response, doing)
        if response.status_code != 200:
            raise GitHubUnavailable(f"GitHub answered {response.status_code} while {doing}")
        data = self._json(response, doing)
        installation_id, account = data.get("id"), (data.get("account") or {}).get("login")
        if type(installation_id) is not int or installation_id <= 0:
            raise GitHubUnavailable(f"GitHub answered without a usable installation id while {doing}")
        login = account if isinstance(account, str) and LOGIN.fullmatch(account) else owner
        granted = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
        held = tuple(sorted((k, v) for k, v in granted.items() if isinstance(k, str) and isinstance(v, str)))
        found = Installation(installation_id, login, held)
        self._installations[key] = (self._clock() + INSTALLATION_CACHE_SECONDS, found)
        return found

    async def create_token(
        self, installation: Installation, repos: Iterable[str], permissions: dict[str, str] | None = None
    ) -> InstallationToken:
        names = tuple(sorted(dict.fromkeys(repos)))
        if not names:
            raise ValueError("a token is asked for at least one repo")
        permissions = dict(permissions or GITHUB_PERMISSIONS)
        account = installation.account
        full = ", ".join(f"{account}/{name}" for name in names)
        doing = f"asking the GitHub App for a token for {full}"
        response = await self._call(
            "POST",
            f"{self.config.github_api_url}/app/installations/{installation.id}/access_tokens",
            doing,
            headers=self._app_headers(),
            json={"repositories": list(names), "permissions": permissions},
        )
        status = response.status_code
        self._refused_app(response, doing)
        if status in (403, 404, 422):
            self._forget(installation.id)
        if status == 404:
            raise GitHubRefused(no_longer_installed(account))
        if status == 403:
            raise GitHubRefused(f"GitHub refused a token for {full}: the App's installation on {account} is suspended")
        if status == 422:
            raise GitHubRefused(
                f"GitHub refused a token for {full}: the App's installation on {account} does not cover each of them "
                f"with {', '.join(f'{name}: {level}' for name, level in permissions.items())}"
            )
        if status != 201:
            raise GitHubUnavailable(f"GitHub answered {status} while {doing}")
        data = self._json(response, doing)
        token, expires_at = data.get("token"), _timestamp(data.get("expires_at"))
        if not (isinstance(token, str) and token) or expires_at is None:
            raise GitHubUnavailable(f"GitHub answered without a usable token and expires_at while {doing}")
        granted = data.get("permissions")
        return InstallationToken(
            installation, names, dict(granted) if isinstance(granted, dict) else permissions, expires_at, token
        )

    async def revoke(self, token: str) -> bool:
        doing = "revoking a token of the GitHub App"
        headers = {**API_HEADERS, "Authorization": f"Bearer {token}"}
        url = f"{self.config.github_api_url}/installation/token"
        response = await self._call("DELETE", url, doing, headers=headers)
        if response.status_code == 204:
            return True
        if response.status_code == 401:
            return False
        raise GitHubUnavailable(f"GitHub answered {response.status_code} while {doing}")

    async def push_refusal(self, token: str, owner: str, repo: str, pusher: Pusher) -> str | None:
        key = (pusher.login.lower(), pusher.github_id, owner.lower(), repo.lower())
        until = self._pushers.get(key)
        if until is not None and until > self._clock():
            return None
        doing = f"asking GitHub whether {pusher.login} may push to {owner}/{repo}"
        path = "/".join(quote(part, safe="") for part in (owner, repo, "collaborators", pusher.login, "permission"))
        headers = {**API_HEADERS, "Authorization": f"Bearer {token}"}
        response = await self._call("GET", f"{self.config.github_api_url}/repos/{path}", doing, headers=headers)
        if response.status_code == 404:
            return cannot_push(pusher.login, owner, repo, "GitHub knows no collaborator of that login there")
        if response.status_code != 200:
            raise GitHubUnavailable(f"GitHub answered {response.status_code} while {doing}")
        data = self._json(response, doing)
        role, permission = data.get("role_name"), data.get("permission")
        account = data.get("user") if isinstance(data.get("user"), dict) else {}
        if pusher.github_id is not None and account.get("id") != pusher.github_id:
            return cannot_push(
                pusher.login,
                owner,
                repo,
                f"the GitHub account named {pusher.login} now is not the one that signed in to the hub; sign in again",
            )
        if role not in PUSH_PERMISSIONS and permission not in PUSH_PERMISSIONS:
            held = role or permission or "none"
            return cannot_push(pusher.login, owner, repo, f"their role there is {held}, and pushing needs write")
        self._pushers[key] = self._clock() + PERMISSION_CACHE_SECONDS
        return None

    async def _token_for_pushers(
        self,
        installation: Installation,
        members: list[tuple[str, str]],
        pusher: Pusher,
        missing: dict[str, str],
        permissions: dict[str, str] | None = None,
        *,
        workflows: bool = True,
        pull_requests: bool = True,
    ) -> InstallationToken | None:
        permissions = self.run_permissions(installation, permissions, workflows=workflows, pull_requests=pull_requests)
        token = await self.create_token(installation, [repo for _, repo in members], permissions)
        allowed = []
        try:
            for owner, repo in members:
                refusal = await self.push_refusal(token.token, owner, repo, pusher)
                if refusal is None:
                    allowed.append((owner, repo))
                else:
                    missing[f"{owner}/{repo}"] = refusal
        except GitHubUnavailable:
            await self.revoke_quietly(token)
            raise
        if len(allowed) == len(members):
            return token
        await self.revoke_quietly(token)
        if not allowed:
            return None
        return await self.create_token(installation, [repo for _, repo in allowed], permissions)

    def run_permissions(
        self,
        installation: Installation,
        permissions: dict[str, str] | None,
        *,
        workflows: bool = True,
        pull_requests: bool = True,
    ) -> dict[str, str]:
        permissions = dict(permissions or GITHUB_PERMISSIONS)
        writes = permissions.get("contents") == "write" and not self.curator
        if writes and pull_requests:
            for extra in (GITHUB_PULL_REQUEST_PERMISSIONS, GITHUB_ISSUE_PERMISSIONS):
                if installation.holds(extra):
                    permissions.update(extra)
        if writes and workflows and installation.holds(GITHUB_WORKFLOW_PERMISSIONS):
            permissions.update(GITHUB_WORKFLOW_PERMISSIONS)
        for name, level in GITHUB_CI_READ_PERMISSIONS.items():
            if name not in permissions and installation.holds({name: level}):
                permissions[name] = level
        return permissions

    async def revoke_quietly(self, token: InstallationToken) -> None:
        try:
            await self.revoke(token.token)
        except GitHubUnavailable as exc:
            log.warning("a GitHub token made and not handed out is left to expire", extra={"why": str(exc)})

    async def tokens(
        self,
        repos: Iterable[tuple[str, str]],
        pusher: Pusher,
        permissions: dict[str, str] | None = None,
        *,
        workflows: bool = True,
        pull_requests: bool = True,
    ) -> AppTokens:
        wanted: dict[tuple[str, str], tuple[str, str]] = {}
        for owner, repo in repos:
            wanted.setdefault((owner.lower(), repo.lower()), (owner, repo))
        missing: dict[str, str] = {}
        groups: dict[int, tuple[Installation, list[tuple[str, str]]]] = {}
        outage: str | None = None
        for owner, repo in wanted.values():
            if outage is not None:
                missing[f"{owner}/{repo}"] = outage
                continue
            try:
                found = await self.installation(owner, repo)
            except GitHubUnavailable as exc:
                outage = missing[f"{owner}/{repo}"] = str(exc)
                continue
            if found is None:
                missing[f"{owner}/{repo}"] = not_installed(owner, repo)
            else:
                groups.setdefault(found.id, (found, []))[1].append((owner, repo))
        made: list[InstallationToken] = []
        for installation, members in groups.values():
            reason = outage
            if reason is None:
                try:
                    token = await self._token_for_pushers(
                        installation,
                        members,
                        pusher,
                        missing,
                        permissions,
                        workflows=workflows,
                        pull_requests=pull_requests,
                    )
                    if token is not None:
                        made.append(token)
                    continue
                except GitHubUnavailable as exc:
                    outage = reason = str(exc)
                except GitHubRefused as exc:
                    reason = str(exc)
            for owner, repo in members:
                missing.setdefault(f"{owner}/{repo}", reason)
        return AppTokens(made, missing, frozenset(repo for repo, why in missing.items() if outage and why == outage))
