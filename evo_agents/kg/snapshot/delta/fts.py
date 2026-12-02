"""A full-text table (``evo_agents.kg.snapshot.fts.Table``) after a delta (``Table.updated``), with numpy: the
postings of the rows kept renumbered, those of the rows added cut into tokens and merged in by (token, row), the
vocabulary of both, and a trigram table's texts joined again from the bytes of the old ones."""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import Counter
from collections.abc import Sequence
from typing import Any

from evo_agents.kg.snapshot import fts as snapshot_fts
from evo_agents.kg.snapshot.fts import APART, Table, trigrams

try:
    import numpy as _np
except ImportError:  # ``Table.updated`` makes a new table instead
    _np = None


def updated(table: Table, rows: Sequence[Sequence[str]], old: Sequence[int]) -> Table | None:
    """``Table.updated`` with numpy; None when the rows kept are not in their order in ``table``."""
    np = _np
    assert np is not None
    out = Table.__new__(Table)
    out.tokenize, out.columns = table.tokenize, table.columns
    before = np.asarray(old, dtype=np.int64).reshape(-1)
    kept = before >= 0
    if not table.columns or not np.all(np.diff(before[kept]) > 0):
        return None
    fresh = np.flatnonzero(~kept)
    out.rows = tuple(rows)  # a row kept is this table's tuple: only a new one may be another sequence
    if not all(isinstance(out.rows[j], tuple) for j in fresh.tolist()):
        out.rows = tuple(r if isinstance(r, tuple) else tuple(r) for r in rows)
    words, owner, records, sizes = _new_postings(
        [out.rows[j] for j in fresh], fresh.tolist(), out.tokenize, out.columns
    )
    remap = np.full(len(table.rows), -1, dtype=np.int64)
    remap[before[kept]] = np.flatnonzero(kept)
    added = sorted(t for t in words if t not in table.token_ids)
    shift, merged = _vocabulary(table.vocabulary, added)
    _merge_records(out, table, remap, _new_records(table, (words, owner, records), shift, merged), (shift, merged))
    sized = np.zeros(len(out.rows), dtype=np.uint32)
    if table.sizes:
        sized[kept] = np.frombuffer(table.sizes, dtype=np.uint32)[before[kept]]
    if len(sizes):
        sized[fresh] = np.frombuffer(sizes, dtype=np.uint32)
    out.sizes = array("I")
    out.sizes.frombytes(sized.tobytes())
    out.total = int(sized.sum(dtype=np.uint64))
    out.avgdl = out.total / len(out.rows) if out.rows else 0.0
    out.flat, out.fast = None, True
    out._normed()
    out.joined = _joined_updated(out, table, before, fresh) if out.tokenize is trigrams else None
    out.phrases = {}
    return out


def _vocabulary(vocabulary: list[str], added: list[str]):
    """(each old token's number among the tokens of both, the tokens of both, sorted)."""
    np = _np
    assert np is not None
    at = [bisect_left(vocabulary, t) for t in added]
    shift = np.arange(len(vocabulary), dtype=np.int64) + np.searchsorted(
        np.asarray(at, dtype=np.int64), np.arange(len(vocabulary)), side="right"
    )
    if not added:
        return shift, vocabulary
    merged: list[str] = []
    last = 0
    for i, t in zip(at, added, strict=True):
        merged.extend(vocabulary[last:i])
        merged.append(t)
        last = i
    merged.extend(vocabulary[last:])
    return shift, merged


def _new_records(table: Table, new: tuple, shift, merged: list[str]) -> tuple:
    """The records of the new rows (``_new_postings``: tokens, owner, records), by token then row: (token number
    among ``merged``, its number in ``table`` or -1, where ``table``'s records of the tokens after it start, [row,
    c0, ...])."""
    np = _np
    assert np is not None
    words, owner, records = new
    if not words:
        return _ints(0), _ints(0), _ints(0), records
    offsets = np.frombuffer(table.offsets, dtype=np.int64)
    olds, number, start = [], [], []
    for t in words:
        i = table.token_ids.get(t)
        olds.append(-1 if i is None else i)
        number.append(int(shift[i]) if i is not None else bisect_left(merged, t))
        start.append(0 if i is not None else int(offsets[bisect_left(table.vocabulary, t)]))
    tokens, olds, start = (np.asarray(x, dtype=np.int64)[owner] for x in (number, olds, start))
    order = np.lexsort((records[:, 0], tokens))
    return tokens[order], olds[order], start[order], records[order]


def _ints(n: int):
    assert _np is not None
    return _np.zeros(n, dtype=_np.int64)


def _merge_records(out: Table, table: Table, remap, new: tuple, vocabulary: tuple) -> None:
    """Give ``out`` the CSR of ``table``'s records of the rows ``remap`` keeps, renumbered by it, with the records
    ``new`` (``_new_records``) put in their places, over the tokens of ``vocabulary`` (shift, merged) some record
    holds."""
    np = _np
    assert np is not None
    shift, merged = vocabulary
    tokens, olds, start, records = new
    offsets = np.frombuffer(table.offsets, dtype=np.int64)
    docs = remap.astype(np.int32)[table.docs] if len(table.docs) else _ints(0)
    held = docs >= 0
    at = _new_places(table, remap, olds, start, records[:, 0])
    wide = np.int32 if len(held) < 2**31 else np.int64  # half the bytes to write and read again
    before = np.zeros(len(held) + 1, dtype=wide)
    np.cumsum(held, dtype=wide, out=before[1:])
    placed = before[at] + np.arange(len(at), dtype=np.int64)
    size = int(before[-1]) + len(at)
    out.docs = np.empty(size, dtype=np.int32)
    snapshot_fts.copy_kept(out.docs, docs, held, placed)
    out.docs[placed] = records[:, 0]
    out.counts = np.empty((size, table.columns), dtype=np.uint32)
    snapshot_fts.copy_kept(out.counts, table.counts, held, placed)
    out.counts[placed] = records[:, 1:]
    per = np.zeros(len(merged), dtype=np.int64)
    per[shift] = before[offsets[1:]] - before[offsets[:-1]]
    if len(tokens):
        per += np.bincount(tokens, minlength=len(merged))
    used = per > 0
    out.vocabulary = [t for t, h in zip(merged, used.tolist(), strict=True) if h]
    out.token_ids = {t: i for i, t in enumerate(out.vocabulary)}
    ends = np.zeros(len(out.vocabulary) + 1, dtype=np.int64)
    np.cumsum(per[used], out=ends[1:])
    out.offsets = array("q")
    out.offsets.frombytes(ends.tobytes())


def _new_places(table: Table, remap, olds, start, rows):
    """Where each new record (its token's number in ``table`` or -1, where ``table``'s records of the tokens after it
    start, its row) goes among ``table``'s records: the number of the old record it lands before."""
    np = _np
    assert np is not None
    offsets = np.frombuffer(table.offsets, dtype=np.int64)
    # where a new record goes among the old ones: by (token, row), each old row placed by its number after the update,
    # one dropped between those of the rows kept around it; found by a binary search in its token's records, all the
    # new records at once, not by a key over every record
    rank = np.maximum.accumulate(remap) if len(remap) else np.zeros(0)
    rank = rank + np.where(remap >= 0, 0.0, 0.5)
    at = start.copy()
    within = np.flatnonzero(olds >= 0)
    if len(within):
        token = olds[within]
        least = np.searchsorted(rank, rows[within])  # the first old row placed at or after the new one
        lo, hi = offsets[token], offsets[token + 1]
        found = lo.copy()
        searching = np.arange(len(within))  # the searches still open, the others dropped as they close
        while len(searching):
            open_ = lo < hi
            if not open_.all():
                found[searching[~open_]] = lo[~open_]
                searching, lo, hi, least = searching[open_], lo[open_], hi[open_], least[open_]
                if not len(searching):
                    break
            mid = (lo + hi) // 2
            below = table.docs[mid] < least
            lo = np.where(below, mid + 1, lo)
            hi = np.where(below, hi, mid)
        at[within] = found
    return at


def _new_postings(rows, numbers: list[int], tokenize, columns: int) -> tuple[list[str], Any, Any, array]:
    """The records of the few rows a delta adds, as ``_postings`` counts them: (their tokens, per record the number
    of its token among them, the records [row, c0, c1, ...] by token then row, the tokens of each row). Each (token,
    row, column) count is listed by C loops (``Counter``, ``map``) and the records grouped by numpy, not built one
    pair at a time in Python."""
    np = _np
    assert np is not None
    # each distinct text cut once (a path or kind many rows repeat): its tokens distinct, how often each, how many
    keys: list[str] = []
    values = array("I")
    held_by: list[int] = []
    sized: list[int] = []
    texts = array("q")  # per (row, column), the number of its text
    sizes = array("I")
    cut: dict = {}
    for row in rows:
        size = 0
        for text in row:
            n = cut.get(text)
            if n is None:
                tokens = tokenize(text or "")
                held = Counter(tokens)
                n = cut[text] = len(sized)
                keys += held
                values.extend(held.values())
                held_by.append(len(held))
                sized.append(len(tokens))
            size += sized[n]
            texts.append(n)
        sizes.append(size)
    if not keys:
        return [], _ints(0), np.zeros((0, columns + 1), dtype=np.uint32), sizes
    numbered = {t: i for i, t in enumerate(dict.fromkeys(keys))}  # in the order a row first holds each
    by_text = np.fromiter(map(numbered.__getitem__, keys), dtype=np.int64, count=len(keys))
    lengths = np.asarray(held_by, dtype=np.int64)
    firsts = np.cumsum(lengths) - lengths
    text = np.frombuffer(texts, dtype=np.int64)
    per = lengths[text]  # per (row, column), how many tokens it holds distinct
    heads = np.cumsum(per) - per
    taken = np.repeat(firsts[text] - heads, per) + np.arange(int(per.sum()), dtype=np.int64)
    tokens = by_text[taken]
    counted = np.frombuffer(values, dtype=np.uint32)[taken]
    cells = np.arange(len(per))
    row = np.repeat(np.asarray(numbers, dtype=np.int64)[cells // columns], per)
    base = int(row.max()) + 1
    pairs, at = np.unique(tokens * base + row, return_inverse=True)  # one record per (token, row), by token then row
    records = np.zeros((len(pairs), columns + 1), dtype=np.uint32)
    records[:, 0] = pairs % base
    records[at.reshape(-1), np.repeat(cells % columns, per) + 1] = counted
    return list(numbered), pairs // base, records, sizes


def _joined_updated(out: Table, table: Table, before, fresh) -> list[tuple]:
    """``out``'s texts joined per column (``Table._joined``): the bytes of the rows kept copied from ``table``'s."""
    np = _np
    assert np is not None
    if table.joined is None or not len(table.rows):
        return [out._joined(c) for c in range(out.columns)]
    kept = np.flatnonzero(before >= 0)
    joined = []
    for c, (whole, starts) in enumerate(table.joined):
        sizes = np.diff(np.append(starts, len(whole) + 1)) - 1
        encoded = [(out.rows[j][c] or "").lower().encode() for j in fresh.tolist()]
        length = np.zeros(len(out.rows), dtype=np.int64)
        length[kept] = sizes[before[kept]]
        length[fresh] = [len(e) for e in encoded]
        at = np.zeros(len(out.rows), dtype=np.int64)
        np.cumsum(length[:-1] + 1, out=at[1:])
        text = np.full(int(length.sum()) + max(len(out.rows) - 1, 0), ord(APART), dtype=np.uint8)
        # the rows kept come in runs, old rows after each other landing after each other: one slice of bytes each,
        # the separators between its rows with them
        old = before[kept]
        cuts = np.flatnonzero((np.diff(kept) != 1) | (np.diff(old) != 1)) + 1
        firsts, lasts = np.concatenate([[0], cuts]), np.concatenate([cuts, [len(kept)]]) - 1
        for a, b in zip(firsts.tolist(), lasts.tolist(), strict=True):
            lo, hi = int(starts[old[a]]), int(starts[old[b]]) + int(sizes[old[b]])
            text[at[kept[a]] : at[kept[a]] + hi - lo] = whole[lo:hi]
        for j, e in zip(fresh.tolist(), encoded, strict=True):
            text[at[j] : at[j] + len(e)] = np.frombuffer(e, dtype=np.uint8)
        joined.append((text, at))
    return joined
