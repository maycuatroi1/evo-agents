"""Text cut to a length (docs/structure.md, Shared infrastructure)."""

from __future__ import annotations

MARK = "..."


def shorten(text: object, limit: int, mark: str = MARK) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - len(mark)] + mark


def one_line(text: object, limit: int, mark: str = MARK) -> str:
    return shorten(" ".join(str(text).split()), limit, mark)
