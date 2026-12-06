"""Moments read from ISO 8601 text, None for anything else (docs/structure.md, Shared infrastructure)."""

from __future__ import annotations

from datetime import datetime, tzinfo


def instant(value: object, zone: tzinfo | None = None) -> datetime | None:
    if isinstance(value, datetime):
        found = value
    elif isinstance(value, str):
        text = value[:-1] + "Z" if value.endswith("z") else value
        try:
            found = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    return found.replace(tzinfo=zone) if found.tzinfo is None and zone is not None else found
