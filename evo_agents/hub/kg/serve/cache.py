"""The snapshots the KG serving process holds, kept on a volume (plan kg-search-fast-under-load, criterion a3): after
each load ``SnapshotCoordinator`` writes the snapshot it holds to ``<directory>/<project id>.snapshot``, and at its
first read of a project after a start it reads that file back instead of every row of the tables, seconds instead of
the minutes a large graph takes.

The file is a cache: it is read only when its header names this FORMAT and the fingerprint of the code that made it
(``fingerprint``: the sources of ``evo_agents.kg.snapshot`` and the graph model, and the interpreter's version), so
a release that changes what a snapshot holds reads the tables again. ``read`` says why a file was not used, and the
load that reads the tables instead names it in ``kg_status`` (``snapshot.loads``). A file of a build older than the
head is still served, and the load after it catches up (``SnapshotCoordinator``). Deleting the directory costs one
read of every row.

The file is a header line of JSON and the snapshot pickled. Only the serving process mounts the volume and reads it,
and it reads nothing it did not write. Its writes and reads give the GIL up as they go (``evo_agents.kg.pacing``), as
a load does, so the process keeps answering meanwhile; a write lands in a temporary file renamed over the old one,
so a process stopped mid-write leaves the last whole file."""

from __future__ import annotations

import copyreg
import hashlib
import io
import itertools
import json
import logging
import os
import pickle
import secrets
import sys
import time
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import MappingProxyType

from evo_agents.kg.pacing import paced
from evo_agents.kg.snapshot.core import Snapshot

log = logging.getLogger(__name__)

FORMAT = 1  # raise when the file's layout changes; a file of another format is read from the tables again
SUFFIX = ".snapshot"
BUFFER = 1 << 20  # bytes the file is read and written by


@cache
def fingerprint() -> str:
    """A digest of what a pickled snapshot depends on: the sources of the snapshot package and of the graph model,
    and the interpreter's minor version. A file of another fingerprint is not read."""
    import evo_agents.kg.graph.model as model
    import evo_agents.kg.snapshot as package

    digest = hashlib.sha256(f"{sys.version_info[0]}.{sys.version_info[1]}".encode())
    root = Path(package.__file__).parent
    for path in [*sorted(root.rglob("*.py")), Path(model.__file__)]:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def path_of(directory: Path, project_id: int) -> Path:
    return directory / f"{project_id}{SUFFIX}"


def proxy(mapping: dict) -> MappingProxyType:
    """A read-only view of ``mapping``: what a pickled one is made again with."""
    return MappingProxyType(mapping)


def _mapping(found: MappingProxyType):
    return proxy, (dict(found),)


_TABLE = copyreg.dispatch_table.copy()
_TABLE[MappingProxyType] = _mapping  # a snapshot's indexes are read-only mappings, which pickle cannot take as such


class _Paced(io.RawIOBase):
    """A file whose reads and writes give the GIL up as a paced loop does: pickle reads and writes it a frame at a
    time, so a snapshot of gigabytes is not one stretch of the interpreter."""

    def __init__(self, file) -> None:
        self._file = file
        self._ticks = paced(itertools.repeat(None))

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        next(self._ticks)
        return self._file.readinto(buffer)

    def write(self, data) -> int:
        next(self._ticks)
        return self._file.write(data)


def write(directory: Path, project_id: int, build_id: int | None, snapshot: Snapshot) -> int:
    """Write ``snapshot`` of build ``build_id`` as the project's file and return its size in bytes. Runs in a
    thread, within ``pacing()`` to give the GIL up as it goes."""
    directory.mkdir(parents=True, exist_ok=True)
    final = path_of(directory, project_id)
    # of this process alone: the old and the new api of a deploy share the directory, and in their containers both
    # may have the same pid
    temporary = final.with_suffix(f".{os.getpid()}.{secrets.token_hex(4)}.tmp")
    header = {
        "format": FORMAT,
        "code": fingerprint(),
        "project_id": project_id,
        "build_id": build_id,
        "content_hash": snapshot.content_hash,
        "written_at": datetime.now(UTC).isoformat(),
    }
    try:
        with open(temporary, "wb", buffering=0) as raw, io.BufferedWriter(_Paced(raw), BUFFER) as out:
            out.write(json.dumps(header).encode() + b"\n")
            pickler = pickle.Pickler(out, protocol=pickle.HIGHEST_PROTOCOL)
            pickler.dispatch_table = _TABLE
            pickler.dump(snapshot)
            out.flush()
            os.fsync(raw.fileno())
        os.replace(temporary, final)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return final.stat().st_size


def header(directory: Path, project_id: int) -> dict | None:
    """The header of the project's file; None without one or for one that does not start with a header."""
    try:
        with open(path_of(directory, project_id), "rb") as file:
            found = json.loads(file.readline())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def stale(found: dict | None) -> str | None:
    """Why a file with header ``found`` is not to be read: None when it is of this FORMAT and fingerprint."""
    if found is None:
        return "no file"
    if found.get("format") != FORMAT:
        return f"format {found.get('format')}, not {FORMAT}"
    if found.get("code") != fingerprint():
        return "written by other code"
    return None


def read(directory: Path, project_id: int) -> tuple[int | None, Snapshot | None, str | None]:
    """(the build of the project's file, its snapshot, None), or (None, None, why it was not read): no file, another
    format or code, or one that fails to read, which is then deleted. Runs in a thread, within ``pacing()``."""
    path = path_of(directory, project_id)
    found = header(directory, project_id)
    why = stale(found)
    if why is not None:
        if found is not None:
            path.unlink(missing_ok=True)
        return None, None, why
    assert found is not None
    start = time.perf_counter()
    try:
        with open(path, "rb", buffering=0) as raw, io.BufferedReader(_Paced(raw), BUFFER) as file:
            file.readline()
            snapshot = pickle.Unpickler(file).load()
    except Exception as exc:
        log.warning("kg snapshot file unreadable; deleted", extra={"project_id": project_id, "path": str(path)})
        path.unlink(missing_ok=True)
        return None, None, f"unreadable: {type(exc).__name__}"
    if not isinstance(snapshot, Snapshot) or snapshot.content_hash != found.get("content_hash"):
        path.unlink(missing_ok=True)
        return None, None, "holds another graph than its header names"
    log.info(
        "kg snapshot file read",
        extra={"project_id": project_id, "build_id": found.get("build_id"), "s": round(time.perf_counter() - start, 3)},
    )
    return found.get("build_id"), snapshot, None
