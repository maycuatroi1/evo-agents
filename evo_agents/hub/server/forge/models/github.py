"""What the hub's calls to GitHub share: errors, accounts, headers and targets."""

from __future__ import annotations

from dataclasses import dataclass

API_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
CONFIG_ERRORS = {
    "incorrect_client_credentials": "GitHub refused the hub's client id or secret",
    "redirect_uri_mismatch": "the app on GitHub does not list EVO_HUB_PUBLIC_URL/v1/auth/web/callback as a callback",
}


class GitHubRefused(Exception):
    pass


class GitHubUnavailable(Exception):
    pass


@dataclass(frozen=True)
class GitHubUser:
    login: str
    id: int


@dataclass(frozen=True)
class Target:
    owner: str
    name: str
