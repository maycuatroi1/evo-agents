"""The Inbox items of credentials that end: their marks, keys, titles and links, which never hold a value."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from evo_agents.hub.accounts import RENEW_WITHIN_DAYS
from evo_agents.hub.runs import core as runs

NOTICE = runs.CREDENTIAL_EXPIRY_NOTICE
SECRET_MARK_DAYS = (RENEW_WITHIN_DAYS, 7, 1)
SHARE_MARK_DAYS = (7,)
EXPIRED, RELOGIN = "expired", "relogin"
SECRETS_LINK = "/credentials?tab=secrets"
MODELS_LINK = "/credentials?tab=models"
SHARING_LINK = "/credentials?tab=sharing"


@dataclass(frozen=True)
class Mark:
    name: str
    crossed_at: datetime


@dataclass(frozen=True)
class Wanted:
    user_id: int
    key: str
    title: str
    link: str
    details: dict


def mark_of(expires_at: datetime, now: datetime, days: tuple[int, ...]) -> Mark | None:
    if expires_at <= now:
        return Mark(EXPIRED, expires_at)
    for count in sorted(days):
        crossed_at = expires_at - timedelta(days=count)
        if crossed_at <= now:
            return Mark(f"{count}d", crossed_at)
    return None


def _stamp(at: datetime) -> int:
    return int(at.timestamp())


def _day(at: datetime) -> str:
    return at.date().isoformat()


def secret_key(secret_id: int, mark: Mark, expires_at: datetime) -> str:
    return f"credential:{secret_id}:{mark.name}:{_stamp(expires_at)}"


def relogin_key(secret_id: int, written_at: datetime) -> str:
    return f"credential:{secret_id}:{RELOGIN}:{_stamp(written_at)}"


def share_key(share_id: int, mark: Mark, expires_at: datetime) -> str:
    return f"share:{share_id}:{mark.name}:{_stamp(expires_at)}"


def secret_title(name: str, mark: Mark, expires_at: datetime) -> str:
    verb = "ended" if mark.name == EXPIRED else "ends"
    return f"{name} {verb} on {_day(expires_at)}"


def relogin_title(name: str, since: datetime) -> str:
    return f"Claude account {name} needs a new sign-in since {_day(since)}"


def share_title(name: str, mark: Mark, expires_at: datetime) -> str:
    verb = "ended" if mark.name == EXPIRED else "ends"
    return f"A share of {name} {verb} on {_day(expires_at)}"
