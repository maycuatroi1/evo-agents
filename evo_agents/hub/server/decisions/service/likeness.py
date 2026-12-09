"""Whether two questions of agents ask the same thing, by comparing their words."""

from __future__ import annotations

import re
from dataclasses import dataclass

WITH_ONE = 0.2
WITH_TWO = 0.05
WITHOUT = 0.5

STOPWORDS = frozenset(
    """
    a about above after again all also am an and any are as at be because been before being below between both but by
    can could did do does doing done for from further had has have having here how i if in into is it its itself just
    let me may might more most must my no nor not now of off on once only or other our out over own same shall she
    should so some still such than that the their them then there these they this those through to too under until up
    us very was we were what when where which while who whom why will with would yes you your
    ask asked asking answer please want wants go goes going get gets getting make made need needs needed ok okay
    one here there instead either whether else
    """.split()
)
_WORD = re.compile(r"[\w][\w./-]*[\w]|[\w]")
_JOINER = re.compile(r"[-/._]")


@dataclass(frozen=True)
class Words:
    names: frozenset[str]
    words: frozenset[str]


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def read(question: str) -> Words:
    names: set[str] = set()
    words: set[str] = set()
    for word in _WORD.findall(question.casefold()):
        if any(ch.isdigit() for ch in word) or _JOINER.search(word):
            names.add(word)
        elif word not in STOPWORDS and len(word) > 1:
            words.add(_stem(word))
    return Words(frozenset(names), frozenset(words))


def overlap(a: frozenset[str], b: frozenset[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _codes(names: frozenset[str]) -> frozenset[str]:
    return frozenset(name for name in names if any(ch.isdigit() for ch in name))


def same_question(first: str, second: str) -> bool:
    a, b = read(first), read(second)
    if _codes(a.names - b.names) and _codes(b.names - a.names):
        return False
    near = overlap(a.words, b.words)
    if a.names and b.names:
        alike = len(a.names & b.names)
        if alike >= 2:
            return near >= WITH_TWO
        return alike == 1 and near >= WITH_ONE
    return near >= WITHOUT


__all__ = ["WITH_ONE", "WITH_TWO", "WITHOUT", "Words", "overlap", "read", "same_question"]
