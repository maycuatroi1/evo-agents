"""Pairing codes and the joins they make: the form of a code (Crockford base32, CODE_LENGTH characters written
XXXX-XXXX, the first SELECTOR_LENGTH kept in clear), how long a pairing lasts and how many a member holds, the wrong
tries that lock one, the refused joins an address may make, and the texts of the refusals."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Literal

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_READ_AS = str.maketrans({"O": "0", "I": "1", "L": "1"})
CODE_LENGTH = 8
SELECTOR_LENGTH = 4
PAIRING_TTL = timedelta(minutes=10)
PAIRING_KEPT = timedelta(days=1)
MAX_LIVE_PAIRINGS = 5
MAX_WRONG_TRIES = 5
PAIRING_PURPOSE = "pairing-code"
JOIN_REFUSALS = 10
JOIN_WINDOW_SECONDS = 600.0
MAX_JOIN_CLIENTS = 10_000
DRAWS = 20
REFUSED_CODE = (
    "the pairing code is wrong, expired, used already or locked after 5 wrong tries: create a new one on the web"
)
NO_SECRET = "pairing codes need EVO_HUB_SESSION_SECRET, which this hub does not have: ask its operator to set it"


def new_code() -> str:
    return "".join(secrets.choice(CROCKFORD) for _ in range(CODE_LENGTH))


def normal_code(text: str) -> str | None:
    code = "".join(text.split()).replace("-", "").upper().translate(_READ_AS)
    if len(code) != CODE_LENGTH or any(char not in CROCKFORD for char in code):
        return None
    return code


def shown_code(code: str) -> str:
    return f"{code[:SELECTOR_LENGTH]}-{code[SELECTOR_LENGTH:]}"


def pairing_status(used: bool, attempts: int, expired: bool) -> Literal["joined", "locked", "expired", "waiting"]:
    if used:
        return "joined"
    if attempts >= MAX_WRONG_TRIES:
        return "locked"
    return "expired" if expired else "waiting"
