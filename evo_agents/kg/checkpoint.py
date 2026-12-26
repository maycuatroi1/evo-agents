"""The results of a build's long stages kept in the project's cache under a key of the build's inputs, so a build
that takes over a stopped one with the same inputs reads them instead of computing them again."""

from __future__ import annotations

import dataclasses
import gzip
import logging
import os
import pickle
import shutil
import uuid
import zlib
from itertools import islice
from pathlib import Path

log = logging.getLogger(__name__)

FORMAT = 1
CHUNK = 20_000
LEVEL = 1
SUFFIX = ".pickle.gz"
ONE, MANY, DATACLASS = "one", "many", "dataclass"
UNREADABLE = (
    OSError,
    EOFError,
    ValueError,
    TypeError,
    AttributeError,
    ImportError,
    IndexError,
    KeyError,
    zlib.error,
    pickle.UnpicklingError,
)
BROKEN = (EOFError, gzip.BadGzipFile, zlib.error, pickle.UnpicklingError)
NOT_FOUND, HEADER_MISMATCH, BROKEN_FILE, LOADED = "not_found", "header_mismatch", "unreadable", "loaded"


class Checkpoint:
    def __init__(self, root: Path, key: str) -> None:
        self.root, self.key = root, key
        self.loaded: list[str] = []
        self.reads: dict[str, str] = {}

    def _path(self, name: str) -> Path:
        return self.root / f"{name}{SUFFIX}"

    def load(self, name: str) -> dict | None:
        path = self._path(name)
        self.reads.pop(name, None)
        mismatch = False
        try:
            if not path.is_file():
                self.reads[name] = NOT_FOUND
                return None
            with gzip.open(path, "rb") as handle:
                if pickle.load(handle) != (FORMAT, self.key):
                    mismatch = True
                    raise ValueError("another build's checkpoint")
                parts = _read_parts(handle)
        except UNREADABLE as exc:
            log.info("kg checkpoint not reused", extra={"checkpoint": name, "reason": f"{type(exc).__name__}: {exc}"})
            if mismatch:
                self.reads[name] = HEADER_MISMATCH
            elif isinstance(exc, BROKEN):
                self.reads[name] = BROKEN_FILE
            _discard(path)
            return None
        self.loaded.append(name)
        self.reads[name] = LOADED
        log.info("kg checkpoint reused", extra={"checkpoint": name})
        return parts

    def save(self, name: str, parts: dict) -> None:
        path = self._path(name)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            for stale in self.root.glob(f".{path.name}.*.tmp"):
                stale.unlink(missing_ok=True)
            with gzip.open(tmp, "wb", compresslevel=LEVEL) as handle:
                writer = pickle.Pickler(handle, pickle.HIGHEST_PROTOCOL)
                writer.dump((FORMAT, self.key))
                _write_parts(writer, parts)
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001
            log.warning("kg checkpoint not kept", extra={"checkpoint": name, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            _discard(tmp)

    def clear(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def _discard(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning(
            "kg checkpoint file not removed", extra={"path": path.name, "error": f"{type(exc).__name__}: {exc}"}
        )


def _dump(writer: pickle.Pickler, value) -> None:
    writer.dump(value)
    # the memo holds every object pickled so far: cleared, it stays as small as one chunk on a graph of millions, and
    # each value reads with an unpickler of its own, whose memo starts empty too
    writer.clear_memo()


def _write_parts(writer: pickle.Pickler, parts: dict) -> None:
    _dump(writer, tuple(parts))
    for value in parts.values():
        _write(writer, value)


def _write(writer: pickle.Pickler, value) -> None:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        names = tuple(f.name for f in dataclasses.fields(value))
        _dump(writer, (DATACLASS, type(value), names))
        for name in names:
            _write(writer, getattr(value, name))
    elif type(value) in (dict, tuple, list) and len(value) > CHUNK:
        items = iter(value.items()) if type(value) is dict else iter(value)
        chunks = -(-len(value) // CHUNK)
        _dump(writer, (MANY, type(value), chunks))
        for _ in range(chunks):
            _dump(writer, list(islice(items, CHUNK)))
    else:
        _dump(writer, (ONE, value))


def _read_parts(handle) -> dict:
    names = pickle.load(handle)
    return {name: _read(handle) for name in names}


def _read(handle):
    head = pickle.load(handle)
    if head[0] == ONE:
        return head[1]
    if head[0] == DATACLASS:
        _, cls, names = head
        fields = {f.name: f for f in dataclasses.fields(cls)}
        if tuple(fields) != names:
            raise ValueError(f"{cls.__name__} has other fields than its checkpoint")
        values = {name: _read(handle) for name in names}
        made = cls(**{n: v for n, v in values.items() if fields[n].init})
        for name, value in values.items():
            if not fields[name].init:
                object.__setattr__(made, name, value)
        return made
    _, kind, chunks = head
    items: list = []
    for _ in range(chunks):
        items.extend(pickle.load(handle))
    return dict(items) if kind is dict else kind(items)
