"""Values held pickled and compressed until read, a fresh copy at each read, to keep a build's facts out of memory."""

from __future__ import annotations

import pickle
import zlib
from collections.abc import Iterator, Mapping

LEVEL = 1


class Packed(Mapping):
    def __init__(self) -> None:
        self._held: dict[str, bytes] = {}

    def __setitem__(self, key: str, value) -> None:
        self._held[key] = zlib.compress(pickle.dumps(value, pickle.HIGHEST_PROTOCOL), LEVEL)

    def __getitem__(self, key: str):
        return pickle.loads(zlib.decompress(self._held[key]))

    def __iter__(self) -> Iterator[str]:
        return iter(self._held)

    def __len__(self) -> int:
        return len(self._held)

    def size(self) -> int:
        return sum(len(v) for v in self._held.values())
