"""Exploration of kg_search's ranking: a share of the hub's searches puts an unread candidate at rank 4 or 5.

docs/kg-rank-design.md, section Exploration, has how its chance is kept and read."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

RATE = 0.05
RANKS = (4, 5)
POOL = 20
MARK = "explored: rank {rank}, p={p:.6g}, [{ref}]"
MARKED = re.compile(r"^explored: rank (\d+), p=([0-9.eE+-]+), \[([^\[\]\s]+)\]\s*$", re.M)

ENDS_MARKED = re.compile(r"explored: rank \d+, p=[0-9.eE+-]+, \[.*\]\s*")


@dataclass
class Explorer:
    rate: float | None = None
    rng: random.Random = field(default_factory=random.Random)

    def pick(self, results: list, candidates: list, limit: int) -> tuple[int, int, float] | None:
        rate = RATE if self.rate is None else self.rate
        if rate <= 0 or self.rng.random() >= rate:
            return None
        pool = candidates[:POOL]
        ranks = [r for r in RANKS if r <= limit and r - 1 <= len(results)]
        if not pool or not ranks:
            return None
        rank = self.rng.choice(ranks)
        index = self.rng.randrange(len(pool))
        return index, rank, rate / len(ranks) / len(pool)


def marked(text: str) -> tuple[int, float, str] | None:
    found = MARKED.search(str(text or ""))
    if found is None:
        return None
    try:
        return int(found.group(1)), float(found.group(2)), found.group(3)
    except ValueError:
        return None


def ends_marked(text: str) -> bool:
    return ENDS_MARKED.fullmatch(str(text or "").rsplit("\n", 1)[-1]) is not None
