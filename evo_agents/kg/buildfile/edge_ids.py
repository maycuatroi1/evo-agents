"""The edge numbers of a build's file by edge id: 64-bit keys of the ids, sorted once, read from the mapped id bytes."""

from __future__ import annotations

import hashlib

PLAIN_SIZE = 18
PLAIN_HEAD = b"e:"
HEX_DIGITS = b"0123456789abcdef"
KEY_BYTES = 8


def _numpy():
    import numpy

    return numpy


def _hashed(raw: bytes) -> int:
    return int.from_bytes(hashlib.blake2b(raw, digest_size=KEY_BYTES).digest(), "big")


def key_of(raw: bytes) -> int:
    body = raw[len(PLAIN_HEAD) :]
    if len(raw) == PLAIN_SIZE and raw.startswith(PLAIN_HEAD) and all(c in HEX_DIGITS for c in body):
        return int(body, 16)
    return _hashed(raw)


class EdgeIds:
    def __init__(self, core):
        np = _numpy()
        off = np.frombuffer(core.array("edges.ids.off"), dtype=np.uint64).astype(np.int64)
        held = core.array("edges.ids.data")
        data = np.frombuffer(held, dtype=np.uint8) if len(held) else np.zeros(0, dtype=np.uint8)
        start, size = off[:-1], np.diff(off)
        keys = np.zeros(len(start), dtype=np.uint64)
        plain = size == PLAIN_SIZE
        if len(data):
            last = len(data) - 1
            plain &= data[np.minimum(start, last)] == PLAIN_HEAD[0]
            plain &= data[np.minimum(start + 1, last)] == PLAIN_HEAD[1]
        at = np.flatnonzero(plain)
        if len(at):
            digits = np.full(256, 255, dtype=np.uint8)
            digits[np.frombuffer(HEX_DIGITS, dtype=np.uint8)] = np.arange(16, dtype=np.uint8)
            width = PLAIN_SIZE - len(PLAIN_HEAD)
            nibbles = digits[data[start[at, None] + len(PLAIN_HEAD) + np.arange(width)]]
            good = (nibbles != 255).all(axis=1)
            values = np.zeros(len(at), dtype=np.uint64)
            for j in range(width):
                values = (values << np.uint64(4)) | nibbles[:, j].astype(np.uint64)
            keys[at[good]] = values[good]
            plain[at[~good]] = False
        for k in np.flatnonzero(~plain).tolist():
            keys[k] = _hashed(bytes(data[start[k] : start[k] + size[k]]))
        order = np.argsort(keys, kind="stable")
        self.keys = keys[order]
        self.order = order.astype(np.uint32)

    def candidates(self, edge_id: str) -> list[int]:
        np = _numpy()
        key = np.uint64(key_of(edge_id.encode()))
        lo, hi = np.searchsorted(self.keys, key, "left"), np.searchsorted(self.keys, key, "right")
        return self.order[lo:hi].tolist()
