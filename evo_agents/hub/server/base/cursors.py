"""The cursor of a page whose rows are ordered by a time and an id: opaque to the caller, checked when it comes back."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime

from fastapi import HTTPException

MAX_ID = 2**63 - 1


def encode_cursor(at: datetime, row_id: int) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{row_id}".encode()).rstrip(b"=").decode()


def decode_cursor(value: str) -> tuple[datetime, int]:
    try:
        text = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        at_text, _, id_text = text.partition("|")
        at, row_id = datetime.fromisoformat(at_text), int(id_text)
    except (ValueError, UnicodeError, binascii.Error):
        at, row_id = None, 0
    if at is None or at.tzinfo is None or not 1 <= row_id <= MAX_ID:
        raise HTTPException(422, "cursor is not one this hub handed out: start again without it")
    return at, row_id
