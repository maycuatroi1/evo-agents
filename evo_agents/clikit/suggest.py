"""What the parser says when a command line is wrong: the usage of the deepest command chosen, and a few safe
suggestions. A command that destroys something (``remove``, ``delete``, ...) is suggested only for a word that is
one character away from it, so a typo never leads to it by more than a slip of the finger.
"""

from __future__ import annotations

import argparse
import difflib
import re
from collections.abc import Callable, Iterable, Iterator

MAX_SUGGESTIONS = 3
DESTRUCTIVE_VERBS = frozenset({"remove", "delete", "revoke", "drop", "prune"})

# (path of words above the wrong one, the wrong word, the non-option words typed after it) -> command lines
Elsewhere = Callable[[tuple[str, ...], str, tuple[str, ...]], list[str]]

_INVALID_CHOICE = re.compile(r"invalid choice: '([^']*)'")


def is_destructive(path: str | Iterable[str]) -> bool:
    """Whether the last word of a command path, or one of its dash-separated parts, is a destructive verb."""
    words = path.split() if isinstance(path, str) else list(path)
    return bool(words) and any(part in DESTRUCTIVE_VERBS for part in words[-1].split("-"))


def distance(a: str, b: str) -> int:
    """The edit distance of two words (insert, delete, replace)."""
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            row.append(min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = row
    return previous[-1]


def safe(typed: str, candidate: str) -> bool:
    """A candidate command word may be suggested for ``typed``: a destructive one only within one character."""
    return not is_destructive([candidate]) or distance(typed, candidate) <= 1


def subparsers_of(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def command_tree(parser: argparse.ArgumentParser) -> Iterator[tuple[tuple[str, ...], argparse.ArgumentParser]]:
    """Every command word of the parser's tree, groups and commands, as (path, parser); the root is not listed."""

    def walk(node, path):
        for name, child in subparsers_of(node).items():
            yield (*path, name), child
            yield from walk(child, (*path, name))

    yield from walk(parser, ())


def similar_words(bad: str, choices: Iterable[str]) -> list[str]:
    close = difflib.get_close_matches(bad, list(choices), n=MAX_SUGGESTIONS, cutoff=0.6)
    return [word for word in close if safe(bad, word)]


def flag_hint(extras: list[str], parser: argparse.ArgumentParser) -> str:
    """``did you mean`` for the unknown options among ``extras``, empty when none is close to an option of ``parser``."""
    known = [flag for action in parser._actions for flag in action.option_strings]
    found = []
    for extra in extras:
        if not extra.startswith("-"):
            continue
        name = extra.split("=", 1)[0]
        close = difflib.get_close_matches(name, known, n=1, cutoff=0.6)
        if close:
            found.append(close[0])
    return f" (did you mean {', '.join(found)}?)" if found else ""


def invalid_choice(message: str) -> str | None:
    found = _INVALID_CHOICE.search(message)
    return found.group(1) if found else None
