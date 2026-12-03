"""The acceptance criteria of a use case (plan delivered-means-verified, criterion a1): ac1..acN, read from its field
``expectation`` (the row Expectation or Acceptance criteria of its table of items) as one version has it.

Each line of the field is a criterion, a line break of a table cell (``<br>``) included, and so is each part of a line
split by bullets (``•``); a list marker that starts one (``-``, ``*``, ``1.``, ``2)``, ``ac3:``) is left out. A field
of one line is one criterion. Each criterion carries the digest of its words (``digest``): the hub keeps a result of a
criterion by that digest, so a criterion whose words change in a later version is unchecked again and its results stay
as history, while one that only moved (ac3 that became ac2) keeps them.

The rules are pure, so the feature srs (``evo_agents.hub.server.srs``) and the Loop's gate of delivery
(``evo_agents.hub.server.loop.verification``) both read them; nothing here imports the server.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

FIELD = "expectation"  # the field of a use case that holds its criteria (markdown.ITEM_FIELDS)
CRITERION_ID = r"^ac[1-9][0-9]{0,3}$"
BREAK = re.compile(r"<br\s*/?>|\n", re.IGNORECASE)
BULLET = re.compile(r"\s+•\s+")
MARKER = re.compile(r"^(?:[-*+•]|\(?\d{1,3}[.)]|ac\s*\d{1,4}\s*[.):-])\s+", re.IGNORECASE)


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion of a use case: its id in the version (``ac2``), its words and their digest."""

    id: str
    text: str
    digest: str


def words(text: str) -> str:
    """The words of a criterion as they are compared: Markdown emphasis left out, whitespace runs as one space."""
    return " ".join(text.replace("**", "").replace("`", "").split())


def digest(text: str) -> str:
    """The SHA-256 of the words of a criterion (``words``), in hex."""
    return hashlib.sha256(words(text).encode("utf-8")).hexdigest()


def _parts(field: str) -> list[str]:
    found = []
    for line in BREAK.split(field):
        for part in BULLET.split(line):
            text = words(MARKER.sub("", part.strip()))
            if text:
                found.append(text)
    return found


def criteria(fields: dict | None) -> list[Criterion]:
    """The criteria of a use case whose fields are ``fields``, in order, ac1 first; none when it has no expectation."""
    field = (fields or {}).get(FIELD)
    if not isinstance(field, str) or not field.strip():
        return []
    return [Criterion(f"ac{n}", text, digest(text)) for n, text in enumerate(_parts(field), start=1)]


__all__ = ["CRITERION_ID", "FIELD", "Criterion", "criteria", "digest", "words"]
