"""The acceptance criteria of a use case: ac1..acN, read from its field expectation as one version has it."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

FIELD = "expectation"
CRITERION_ID = r"^ac[1-9][0-9]{0,3}$"
BREAK = re.compile(r"<br\s*/?>|\n", re.IGNORECASE)
BULLET = re.compile(r"\s+•\s+")
MARKER = re.compile(r"^(?:[-*+•]|\(?\d{1,3}[.)]|ac\s*\d{1,4}\s*[.):-])\s+", re.IGNORECASE)


@dataclass(frozen=True)
class Criterion:
    id: str
    text: str
    digest: str


def words(text: str) -> str:
    return " ".join(text.replace("**", "").replace("`", "").split())


def digest(text: str) -> str:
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
    field = (fields or {}).get(FIELD)
    if not isinstance(field, str) or not field.strip():
        return []
    return [Criterion(f"ac{n}", text, digest(text)) for n, text in enumerate(_parts(field), start=1)]


__all__ = ["CRITERION_ID", "FIELD", "Criterion", "criteria", "digest", "words"]
