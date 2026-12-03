"""Join keys a database does not declare, inferred from the values of its columns (``config.infer_joins``).

A pair of columns is a candidate when the target is the one-column primary key of a table (a unique column), the
source is a column of a table that no declared foreign key holds and that is not its own table's one-column primary
key, and both have one type family (integer or text); a column of a table may reference its own table's key. For
each pair:

- the SAMPLE smallest distinct values of the source, at least MIN_VALUES of them, are looked up in the target: the
  share found is the pair's containment, which must reach CONTAINMENT;
- decoys measure how much of that is chance: the sample shifted by each of the integers -SHIFT..-1 and 1..SHIFT (an
  integer pair), and the sample of an unrelated column of the same family (the first, by id, of a table that is
  neither the source's nor the target's) looked up in the target. The pair's decoy is the highest of those shares, and
  its containment must be at least RATIO times it, so a source of small integers that falls in a dense range of ids
  shifted as much as not is no key;
- a ``JOIN ... LIMIT 1`` of the two columns must give a row, else the same join of both sides cast to text must.

Values are read through the connection into this process's memory and go nowhere else: an inferred key carries its
two columns, its containment and its decoy, never a value, and an error on a pair is counted, never shown, since a
driver's message may quote a value. At most MAX_PAIRS pairs are tried, in the order of their ids, so a run is
deterministic.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from evo_agents.kg.connectors.sql.engines import Catalog, Table

SAMPLE = 100  # the smallest distinct values of a source that are looked up
MIN_VALUES = 3  # a source with fewer distinct values says nothing
CONTAINMENT = 0.9  # the share of the sample the target must hold
RATIO = 3.0  # how many times the decoy's share the containment must be
SHIFT = 5  # integer decoys: the sample shifted by -SHIFT..-1 and 1..SHIFT
MAX_PAIRS = 2000  # pairs tried in one run
CHUNK = 500  # values bound in one IN (...)

INTEGER = re.compile(r"^((tiny|small|medium|big)?int(eger)?[0-9]*|int[248]|(small|big)?serial)\b")
TEXT = re.compile(r"^((n)?(var)?char|character|(tiny|medium|long)?text|citext|clob|string|uuid)\b")


@dataclass(frozen=True)
class Inferred:
    table: Table  # the source's table
    column: str
    ref_schema: str
    ref_table: str
    ref_column: str
    containment: float
    decoy: float


@dataclass(frozen=True)
class Col:
    table: Table
    name: str
    family: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.table.schema, self.table.name, self.name)


@dataclass
class Report:
    found: list[Inferred]
    tried: int  # pairs looked up
    failed: int  # pairs an error stopped
    capped: bool  # MAX_PAIRS cut the candidates


def family(type_name: str) -> str | None:
    t = (type_name or "").strip().lower()
    if INTEGER.match(t):
        return "integer"
    if TEXT.match(t):
        return "text"
    return None


def candidates(catalog: Catalog) -> tuple[list[Col], list[Col]]:
    """The sources and the targets of a catalog, each in the order of their keys."""
    sources, targets = [], []
    for table in catalog.tables:
        if table.type != "table":
            continue
        declared = {c for fk in table.foreign_keys for c in fk.columns}
        single = table.primary_key[0] if len(table.primary_key) == 1 else None
        for column in table.columns:
            fam = family(column.type)
            if fam is None:
                continue
            col = Col(table, column.name, fam)
            if column.name == single:
                targets.append(col)
            elif column.name not in declared:
                sources.append(col)
    return sorted(sources, key=lambda c: c.key), sorted(targets, key=lambda c: c.key)


def _normal(value, fam: str):
    if value is None:
        return None
    if fam == "integer":
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return value.decode("utf-8", "replace") if isinstance(value, (bytes, bytearray)) else str(value)


class Reader:
    """The few queries inference needs, on a DB-API connection of ``engine``."""

    def __init__(self, conn, engine: str):
        self.conn = conn
        self.engine = engine
        self.mark = "?" if engine == "sqlite" else "%s"
        self.text = "CHAR" if engine == "mysql" else "TEXT"
        self.samples: dict[tuple, list] = {}

    def name(self, ident: str) -> str:
        if self.engine == "mysql":
            return "`" + ident.replace("`", "``") + "`"
        return '"' + ident.replace('"', '""') + '"'

    def table(self, col: Col) -> str:
        return f"{self.name(col.table.schema)}.{self.name(col.table.name)}"

    def rows(self, sql: str, params=()) -> list:
        cur = self.conn.cursor()
        try:
            cur.execute(sql, tuple(params)) if params else cur.execute(sql)
            return cur.fetchall()
        finally:
            cur.close()

    def rollback(self) -> None:
        try:
            self.conn.rollback()
        except Exception:  # noqa: BLE001 - a connection with nothing to undo
            pass

    def sample(self, col: Col) -> list:
        if col.key not in self.samples:
            c = self.name(col.name)
            sql = f"SELECT DISTINCT {c} FROM {self.table(col)} WHERE {c} IS NOT NULL ORDER BY {c} LIMIT {SAMPLE}"
            values = (_normal(row[0], col.family) for row in self.rows(sql))
            self.samples[col.key] = sorted({v for v in values if v is not None})
        return self.samples[col.key]

    def held(self, target: Col, values: set) -> set:
        """Which of ``values`` the target holds."""
        c = self.name(target.name)
        found = set()
        ordered = sorted(values)
        for start in range(0, len(ordered), CHUNK):
            chunk = ordered[start : start + CHUNK]
            marks = ", ".join([self.mark] * len(chunk))
            sql = f"SELECT DISTINCT {c} FROM {self.table(target)} WHERE {c} IN ({marks})"
            found |= {_normal(row[0], target.family) for row in self.rows(sql, chunk)}
        return found

    def joins(self, source: Col, target: Col) -> bool:
        s, t = f"s.{self.name(source.name)}", f"t.{self.name(target.name)}"
        tables = f"{self.table(source)} s JOIN {self.table(target)} t"
        for on in (f"{s} = {t}", f"CAST({s} AS {self.text}) = CAST({t} AS {self.text})"):
            try:
                if self.rows(f"SELECT 1 FROM {tables} ON {on} LIMIT 1"):
                    return True
            except Exception:  # noqa: BLE001 - types the engine will not compare: the text cast is the retry
                self.rollback()
        return False


def _share(sample: list, held: set) -> float:
    return sum(1 for v in sample if v in held) / len(sample) if sample else 0.0


def _shifted(sample: list) -> dict[int, list]:
    return {k: [v + k for v in sample] for k in range(-SHIFT, SHIFT + 1) if k}


def _unrelated(pool: list[Col], source: Col, target: Col, reader: Reader) -> list:
    """The sample of the first column of the pool, of the pair's family, in a table neither of the pair's."""
    tables = {(source.table.schema, source.table.name), (target.table.schema, target.table.name)}
    for col in pool:
        if col.family == source.family and (col.table.schema, col.table.name) not in tables:
            sample = reader.sample(col)
            if len(sample) >= MIN_VALUES:
                return sample
    return []


def judge(reader: Reader, source: Col, target: Col, pool: list[Col]) -> Inferred | None:
    sample = reader.sample(source)
    if len(sample) < MIN_VALUES:
        return None
    shifts = _shifted(sample) if source.family == "integer" else {}
    other = _unrelated(pool, source, target, reader)
    asked = set(sample) | set(other) | {v for vs in shifts.values() for v in vs}
    held = reader.held(target, asked)
    containment = _share(sample, held)
    if containment < CONTAINMENT:
        return None
    decoy = max([_share(other, held), *(_share(vs, held) for vs in shifts.values())])
    if containment < RATIO * decoy or not reader.joins(source, target):
        return None
    t = target.table
    return Inferred(source.table, source.name, t.schema, t.name, target.name, round(containment, 4), round(decoy, 4))


def pairs(sources: list[Col], targets: list[Col]) -> Iterator[tuple[Col, Col]]:
    for source in sources:
        for target in targets:
            if source.family == target.family:
                yield source, target


def infer(conn, catalog: Catalog) -> Report:
    """The join keys of ``catalog`` its values show, read through ``conn``, a DB-API connection of its engine."""
    reader = Reader(conn, catalog.engine)
    sources, targets = candidates(catalog)
    pool = sorted([*sources, *targets], key=lambda c: c.key)
    report = Report([], 0, 0, False)
    for source, target in pairs(sources, targets):
        if report.tried >= MAX_PAIRS:
            report.capped = True
            break
        report.tried += 1
        try:
            found = judge(reader, source, target, pool)
        except Exception:  # noqa: BLE001 - the message may quote a value: count it, never show it
            reader.rollback()
            report.failed += 1
            continue
        if found is not None:
            report.found.append(found)
    return report
