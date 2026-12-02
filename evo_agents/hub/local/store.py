"""What a local session keeps on this machine (``evo_agents.hub.local.sync``): its file
``~/.evo/hub/local/<session id>.json``, the lock its hooks take on it, and the pruning of the files of old sessions.
Standard library only.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

from evo_agents.hub.client import FILE_MODE, hub_dir
from evo_agents.infra.files import JsonFile, write_atomic
from evo_agents.infra.lock import FileLock

DIRECTORY = "local"  # under ~/.evo/hub
VERSION = 1
KEEP_DAYS = 7


def directory() -> Path:
    return hub_dir() / DIRECTORY


def read_record(path: Path) -> dict | None:
    data = JsonFile(path).read()
    return data if isinstance(data, dict) and data.get("version") == VERSION else None


@contextlib.contextmanager
def locked(path: Path, wait: float) -> Iterator[bool]:
    """True when this process holds the lock of ``path`` (waiting up to ``wait`` seconds for it); False when another
    does, or when the file cannot be made."""
    lock = FileLock(path, mode=FILE_MODE)
    try:
        fd = lock.open()
    except OSError:
        yield False
        return
    os.close(fd)
    with lock.held(wait, 0.02) as got:
        yield got


class Store:
    """The file of one session for one hub."""

    def __init__(self, session_id: str, url: str):
        self.url = url
        self.path = directory() / f"{session_id}.json"
        self.lock = directory() / f"{session_id}.lock"

    def load(self) -> dict | None:
        rec = read_record(self.path)
        return rec if rec is not None and rec.get("hub") == self.url else None

    def save(self, rec: dict) -> None:
        with contextlib.suppress(OSError):  # only ever what waits for the hub
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(self.path, json.dumps(rec, ensure_ascii=False).encode(), FILE_MODE)

    def fresh(self, cwd: str) -> dict:
        return {
            "version": VERSION,
            "hub": self.url,
            "cwd": cwd,
            "project": None,
            "resolved": False,
            "run_id": None,
            "sent": None,
            "wanted": None,
            "seq": 0,
            "events": [],
            "offset": None,
            "flushed": 0.0,
            "touched": time.time(),
            "title": None,
            "account": None,
            "refused_at": None,
        }


def prune(now: float) -> None:
    """Delete the files of sessions untouched for KEEP_DAYS days."""
    with contextlib.suppress(OSError):
        for path in directory().iterdir():
            with contextlib.suppress(OSError):
                if now - path.stat().st_mtime > KEEP_DAYS * 86400:
                    path.unlink()
