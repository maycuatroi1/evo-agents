"""The backlog of a goal that aims at an SRS document: pure functions and constants the Loop, the api and the
command line share."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

DELIVERED, UNDELIVERED, UNKNOWN, DELIVERING = STATES = ("delivered", "undelivered", "unknown", "delivering")
KG, ADMIN, DELIVER = SOURCES = ("kg", "admin", "deliver")
OUT_OF_BACKLOG = (DELIVERED, DELIVERING, UNKNOWN)
BACKLOG_METRIC = "srs.backlog.open"
MAX_GROUP = 15
NOT_DELIVERED_BY_PLAN = ("non_goals",)


@dataclass(frozen=True)
class UseCase:
    ref: str
    title: str
    claim: str | None = None
    heading: str | None = None
    headings: tuple[str, ...] = ()
    version: int | None = field(default=None, compare=False)
    repo: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    use_cases: tuple[UseCase, ...]


def ref_key(ref: str) -> str:
    return " ".join(ref.split()).casefold()


def under(cases: Iterable[UseCase], heading: str | None) -> list[UseCase]:
    if not heading:
        return list(cases)
    wanted = ref_key(heading)
    return [case for case in cases if wanted in {ref_key(name) for name in case.headings}]


def backlog(approved: Iterable[UseCase], ledger: dict[str, str]) -> list[UseCase]:
    found, seen = [], set()
    for case in approved:
        key = ref_key(case.ref)
        if key not in seen and ledger.get(key) not in OUT_OF_BACKLOG:
            seen.add(key)
            found.append(case)
    return found


def _split(key: str, title: str, cases: Sequence[UseCase], limit: int) -> list[Group]:
    by_heading: dict[str, list[UseCase]] = {}
    for case in cases:
        by_heading.setdefault(case.heading or "", []).append(case)
    if len(cases) <= limit or len(by_heading) < 2:
        return [Group(key, title, tuple(cases))]
    return [
        Group(f"{key}/heading:{ref_key(heading)}", f"{title}, {heading or 'no heading'}", tuple(found))
        for heading, found in by_heading.items()
    ]


def _bucket(case: UseCase) -> tuple[str, str]:
    if case.claim and case.claim.strip():
        return f"claim:{ref_key(case.claim)}", case.claim.strip()
    if case.heading:
        return f"heading:{ref_key(case.heading)}", case.heading
    return f"use-case:{ref_key(case.ref)}", case.ref


def groups(cases: Iterable[UseCase], limit: int = MAX_GROUP) -> list[Group]:
    found: dict[str, tuple[str, list[UseCase]]] = {}
    for case in cases:
        key, title = _bucket(case)
        found.setdefault(key, (title, []))[1].append(case)
    return [group for key, (title, members) in found.items() for group in _split(key, title, members, limit)]


@dataclass(frozen=True)
class Held:
    group: Group
    plans: tuple[str, ...]


def plan_text(body) -> str:
    found: list[str] = []

    def walk(value) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, Mapping):
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    if isinstance(body, Mapping):
        walk({key: value for key, value in body.items() if key not in NOT_DELIVERED_BY_PLAN})
    return ref_key("\n".join(found))


def names(text: str, ref: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(ref_key(ref))}(?!\w)", text) is not None


def held(found: Iterable[Group], naming: Mapping[str, Sequence[str]]) -> tuple[list[Group], list[Held]]:
    free, waiting = [], []
    for group in found:
        plans = sorted({plan for case in group.use_cases for plan in naming.get(ref_key(case.ref), ())})
        if plans:
            waiting.append(Held(group, tuple(plans)))
        else:
            free.append(group)
    return free, waiting


def open_count(approved: Iterable[UseCase], ledger: dict[str, str]) -> int:
    return len(backlog(approved, ledger))


__all__ = [
    "ADMIN",
    "BACKLOG_METRIC",
    "DELIVER",
    "DELIVERED",
    "DELIVERING",
    "KG",
    "MAX_GROUP",
    "NOT_DELIVERED_BY_PLAN",
    "OUT_OF_BACKLOG",
    "SOURCES",
    "STATES",
    "UNDELIVERED",
    "UNKNOWN",
    "Group",
    "Held",
    "UseCase",
    "backlog",
    "groups",
    "held",
    "names",
    "open_count",
    "plan_text",
    "ref_key",
    "under",
]
