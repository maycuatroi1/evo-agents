"""Where a build's elements come from (wheres and derivations), which change without its content hash and so stay
out of its file: read per element from the rows of a build (``RowsProvenance``) or from the hub's tables."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

PROVENANCE_BATCH = 256
Wheres = tuple[tuple[str, str | None], ...]
Derivations = tuple[tuple[str, str], ...]


def batches(elem_ids: Iterable[str]) -> Iterator[list[str]]:
    wanted = list(dict.fromkeys(elem_ids))
    for at in range(0, len(wanted), PROVENANCE_BATCH):
        yield wanted[at : at + PROVENANCE_BATCH]


def where_order(row: tuple) -> tuple:
    return row[0], row[1], row[2] is not None, row[2] or ""


class Provenance:
    def of(self, elem_id: str) -> tuple[Wheres, Derivations]:
        return (), ()

    def of_many(self, elem_ids: Iterable[str]) -> dict[str, tuple[Wheres, Derivations]]:
        return {i: self.of(i) for i in dict.fromkeys(elem_ids)}

    async def read(self, elem_id: str) -> tuple[Wheres, Derivations]:
        return self.of(elem_id)

    async def read_many(self, elem_ids: Iterable[str]) -> dict[str, tuple[Wheres, Derivations]]:
        return {i: await self.read(i) for i in dict.fromkeys(elem_ids)}


class RowsProvenance(Provenance):
    def __init__(self, wheres: Iterable[tuple], derivations: Iterable[tuple]):
        self.wheres: dict[str, list] = {}
        self.derivations: dict[str, list] = {}
        for elem, unit, span in sorted(wheres, key=where_order):
            self.wheres.setdefault(elem, []).append((unit, span))
        for elem, units, needs in derivations:
            self.derivations.setdefault(elem, []).append((units, needs))

    @classmethod
    def of_rows(cls, rows) -> RowsProvenance:
        return cls(rows.wheres, rows.derivations)

    def of(self, elem_id: str) -> tuple[Wheres, Derivations]:
        return tuple(self.wheres.get(elem_id, ())), tuple(self.derivations.get(elem_id, ()))
