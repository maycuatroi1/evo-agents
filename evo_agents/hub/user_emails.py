"""Which member an email belongs to: an address a member listed on the hub, or the GitHub noreply address of a login."""

from __future__ import annotations

import re
from collections.abc import Mapping

MAX_EMAIL_CHARS = 254  # the longest address SMTP carries (RFC 5321); user_emails_email_check
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MAX_EMAILS = 20  # a member's rows: an address is taken unchecked, so one member cannot hold the hub's addresses
NOREPLY_DOMAIN = "users.noreply.github.com"
NOREPLY = re.compile(r"(?:[0-9]{1,20}\+)?([A-Za-z0-9][A-Za-z0-9_-]{0,99})@users\.noreply\.github\.com", re.IGNORECASE)


def email_key(email: str) -> str:
    return email.strip().lower()


def email_problem(email: str) -> str | None:
    if len(email) > MAX_EMAIL_CHARS:
        return f"an email address is at most {MAX_EMAIL_CHARS} characters"
    if not EMAIL.fullmatch(email):
        return f"{email!r} is not an email address: it takes one @, no space and a dot in its domain"
    return None


def noreply_login(email: str) -> str | None:
    found = NOREPLY.fullmatch(email.strip())
    return found[1] if found else None


def login_of_email(email: str, known: Mapping[str, str]) -> str | None:
    listed = known.get(email_key(email))
    return listed if listed is not None else noreply_login(email)
