"""An exclusive lock on a file, between the processes of one machine (docs/structure.md, section Shared
infrastructure).

``flock`` where there is ``fcntl``, a one-byte ``msvcrt`` lock on Windows. ``try_lock`` takes it without waiting,
``lock`` waits for it, ``unlock`` lets it go; ``wait_lock`` tries every ``poll`` seconds for at most ``wait`` seconds.
``FileLock(path).held(wait)`` opens the lock file (making its directory), holds the lock for a block and closes it,
yielding whether it got the lock.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

POLL = 0.05


def try_lock(fd: int) -> bool:
    """Take the lock on ``fd`` without waiting; False when another descriptor holds it or it cannot be taken."""
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


def lock(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return
    while not try_lock(fd):
        time.sleep(POLL)


def unlock(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def wait_lock(fd: int, wait: float, poll: float = POLL) -> bool:
    """Take the lock on ``fd``, trying again every ``poll`` seconds; False when another held it ``wait`` seconds."""
    deadline = time.monotonic() + wait
    while not try_lock(fd):
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)
    return True


class FileLock:
    """The lock file ``path``, made ``mode`` (its directory ``dir_mode``, None: as the umask says) when missing."""

    def __init__(self, path: Path | str, *, mode: int = 0o600, dir_mode: int | None = 0o700):
        self.path = Path(path)
        self.mode = mode
        self.dir_mode = dir_mode

    def __repr__(self) -> str:
        return f"FileLock({str(self.path)!r})"

    def open(self) -> int:
        if self.dir_mode is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self.path.parent.mkdir(mode=self.dir_mode, parents=True, exist_ok=True)
        return os.open(self.path, os.O_RDWR | os.O_CREAT, self.mode)

    @contextlib.contextmanager
    def held(self, wait: float = 0.0, poll: float = POLL) -> Iterator[bool]:
        """The lock held for the block, waited for ``wait`` seconds at most: True when this process holds it, False
        when another held it that long."""
        fd = self.open()
        try:
            got = wait_lock(fd, wait, poll)
            try:
                yield got
            finally:
                if got:
                    with contextlib.suppress(OSError):
                        unlock(fd)
        finally:
            os.close(fd)
