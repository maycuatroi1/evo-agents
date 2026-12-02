"""Text cut to a length (docs/structure.md, section Shared infrastructure).

``shorten`` keeps the start of a text and ends it with ``...`` when it is longer than the limit; ``one_line`` first
puts it on one line, each run of whitespace a single space. Both count characters, the mark included.
"""

from __future__ import annotations

MARK = "..."


def shorten(text: object, limit: int, mark: str = MARK) -> str:
    """``str(text)`` in at most ``limit`` characters: whole when it fits, else its start and ``mark``."""
    text = str(text)
    return text if len(text) <= limit else text[: limit - len(mark)] + mark


def one_line(text: object, limit: int, mark: str = MARK) -> str:
    """``str(text)`` on one line, each run of whitespace a single space, ``shorten``-ed to ``limit``."""
    return shorten(" ".join(str(text).split()), limit, mark)
