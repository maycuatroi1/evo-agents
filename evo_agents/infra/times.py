"""Moments read from ISO 8601 text (docs/structure.md, section Shared infrastructure).

``instant`` reads what ``datetime.fromisoformat`` reads, which since Python 3.11 takes ``Z`` for UTC; a trailing
``z`` reads as ``Z`` (RFC 3339 allows both). It never raises: anything that is not such a text reads as None, and
the caller words its own error.
"""

from __future__ import annotations

from datetime import datetime, tzinfo


def instant(value: object, zone: tzinfo | None = None) -> datetime | None:
    """The moment ISO 8601 ``value`` names, set in ``zone`` when it names no zone of its own (None: left naive); a
    datetime as it is (``zone`` applied alike); None for anything else."""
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
