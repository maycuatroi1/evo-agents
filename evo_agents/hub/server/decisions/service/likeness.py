"""Whether two questions of agents ask the same thing (``same_question``): the hub merges an open decision with a new
one that asks what it asks (``twins``), and an answer rule answers a later question like the one it was set on
(``rules``). No model reads them: the words are compared.

A question is read as words, casefolded, without the words any question has (``STOPWORDS``) and a plural's last s.
A word with a digit or a ``-``, ``/``, ``.`` or ``_`` inside, such as ``UC-ORD-7``, ``northwind-mobile`` or
``NODE_AUTH_TOKEN``, names a thing (an identifier); the others say what is asked of it. Two questions that each name
things ask the same thing when they name two of them alike, or one alike and their other words overlap by at least
``WITH_ONE``; naming none alike, they do not. Questions naming nothing, or one naming nothing, ask the same when their
words overlap by at least ``WITHOUT``. The overlap is the Jaccard index of the sets of words.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

WITH_ONE = 0.2  # the overlap of the words of two questions that name one thing alike
WITH_TWO = 0.05  # of two that name two or more things alike
WITHOUT = 0.5  # of two of which one, or both, name nothing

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
    """A question read for comparing: the things it names and its other words."""

    names: frozenset[str]
    words: frozenset[str]


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def read(question: str) -> Words:
    """``question`` read as ``Words``."""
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


def same_question(first: str, second: str) -> bool:
    """Whether questions ``first`` and ``second`` ask the same thing, as the module says."""
    a, b = read(first), read(second)
    near = overlap(a.words, b.words)
    if a.names and b.names:
        alike = len(a.names & b.names)
        if alike >= 2:
            return near >= WITH_TWO
        return alike == 1 and near >= WITH_ONE
    return near >= WITHOUT


__all__ = ["WITH_ONE", "WITH_TWO", "WITHOUT", "Words", "overlap", "read", "same_question"]
