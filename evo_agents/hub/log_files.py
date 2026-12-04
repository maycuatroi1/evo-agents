"""The log files of the hub's services, kept on a volume so they outlive a recreated container.

With EVO_HUB_LOG_DIR set, every hub process that knows its service (``api``, ``worker``, ``worker-kg``, ``deliver`` or
``plugins``, from its command or EVO_HUB_LOG_SERVICE) writes the JSON lines it prints to stderr to
``<dir>/<service>/<host>-<pid>-<UTC time>.log`` as well: one file per process, so the replicas of a service and a
container recreated beside the old one never write to the same file. A file ends at FILE_BYTES or at the end of its
UTC day, and the process opens the next. At start and after each new file the process prunes its service's directory:
files older than EVO_HUB_LOG_DAYS (14) days go, then the oldest until the directory holds at most
EVO_HUB_LOG_MAX_BYTES (2 GiB). A file that cannot be written (a full disk, a read-only mount) turns the files off for
RETRY_SECONDS; the process keeps logging to stderr and never fails for it.

``read`` gives the newest lines of a service's files back, for GET /v1/admin/logs
(``evo_agents.hub.server.hub_admin.service.logs``): files newest first, each read from its end, so at most ``limit``
lines are held whatever the directory's size. Standard library only, like ``evo_agents.hub.log``.
"""

from __future__ import annotations

import heapq
import json
import logging
import os
import re
import socket
import sys
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

DIR_VARIABLE = "EVO_HUB_LOG_DIR"
SERVICE_VARIABLE = "EVO_HUB_LOG_SERVICE"
DAYS_VARIABLE = "EVO_HUB_LOG_DAYS"
MAX_BYTES_VARIABLE = "EVO_HUB_LOG_MAX_BYTES"
SERVICES = ("api", "worker", "worker-kg", "deliver", "plugins")
DAYS = 14  # a file older than this goes
MAX_BYTES = 2 * 1024**3  # per service: the oldest files go past it
FILE_BYTES = 64 * 1024**2  # a file ends past this size
FILE_MODE = 0o640
RETRY_SECONDS = 300  # files off this long after a failed write
SUFFIX = ".log"
_BLOCK = 64 * 1024
_TS = re.compile(rb'^\{"ts": "([^"]+)"')
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")


class LogFilesError(ValueError):
    """A malformed variable of the log files; ``variable`` names it."""

    def __init__(self, variable: str, message: str):
        super().__init__(message)
        self.variable = variable


@dataclass(frozen=True)
class Settings:
    """Where a process writes its log files and how much its service keeps."""

    root: Path
    service: str
    days: int = DAYS
    max_bytes: int = MAX_BYTES

    @property
    def directory(self) -> Path:
        return self.root / self.service


def _positive(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise LogFilesError(name, f"{name} must be a whole number of at least 1, not {raw!r}")
    return value


def directory(env: Mapping[str, str] | None = None) -> Path | None:
    """EVO_HUB_LOG_DIR, or None when the hub keeps no log files."""
    env = os.environ if env is None else env
    raw = (env.get(DIR_VARIABLE) or "").strip()
    return Path(raw) if raw else None


def settings(service: str | None, env: Mapping[str, str] | None = None) -> Settings | None:
    """The log files of a process of ``service`` (EVO_HUB_LOG_SERVICE wins), or None without EVO_HUB_LOG_DIR or a
    service; LogFilesError for a malformed variable."""
    env = os.environ if env is None else env
    root = directory(env)
    service = (env.get(SERVICE_VARIABLE) or "").strip() or service
    if root is None or not service:
        return None
    if service not in SERVICES:
        raise LogFilesError(SERVICE_VARIABLE, f"{SERVICE_VARIABLE} must be one of {', '.join(SERVICES)}, not {service}")
    days = _positive(env, DAYS_VARIABLE, DAYS)
    return Settings(root, service, days, _positive(env, MAX_BYTES_VARIABLE, MAX_BYTES))


def process_name() -> str:
    """``<host>-<pid>``: a container's host name is its own, and two processes of one host differ by pid."""
    return f"{_UNSAFE.sub('-', socket.gethostname()) or 'host'}-{os.getpid()}"


def prune(folder: Path, days: int, max_bytes: int, keep: Path | None = None, now: float | None = None) -> None:
    """Delete the files of ``folder`` older than ``days``, then the oldest until it holds at most ``max_bytes``;
    ``keep`` (the file being written) stays."""
    now = time.time() if now is None else now
    files = []
    for path in folder.glob(f"*{SUFFIX}"):
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append((stat.st_mtime, stat.st_size, path))
    files.sort()
    total = sum(size for _, size, _ in files)
    cutoff = now - days * 86400
    for mtime, size, path in files:
        if path == keep:
            continue
        if mtime >= cutoff and total <= max_bytes:
            break
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        total -= size


class FileHandler(logging.Handler):
    """Writes each formatted record as a line to the process's current file (see the module), never raising."""

    def __init__(self, config: Settings, file_bytes: int = FILE_BYTES):
        super().__init__()
        self.config = config
        self.file_bytes = file_bytes
        self.name_prefix = process_name()
        self.stream = None
        self.path: Path | None = None
        self.day = None
        self.size = 0
        self.off_until = 0.0
        self._safely(self._open)

    def _open(self) -> None:
        now = datetime.now(UTC)
        folder = self.config.directory
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.name_prefix}-{now:%Y%m%dT%H%M%S%fZ}{SUFFIX}"
        # 0640: the group of the directory (hub, on the plugins service's too) reads it, the backends of plugins do not
        self.stream = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, FILE_MODE), "ab")
        self.path, self.day, self.size = path, now.date(), 0
        try:
            prune(folder, self.config.days, self.config.max_bytes, keep=path)
        except OSError:  # another process's file, say; the next new file prunes again
            pass

    def _close(self) -> None:
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass

    def _safely(self, action, *args) -> None:
        try:
            action(*args)
        except Exception as exc:  # a full disk, a read-only mount: stderr goes on alone for a while
            self._close()
            self.off_until = time.monotonic() + RETRY_SECONDS
            line = {
                "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "level": "warning",
                "logger": __name__,
                "msg": f"log files off for {RETRY_SECONDS} s, stderr only: {type(exc).__name__}: {exc}",
            }
            try:
                sys.stderr.write(json.dumps(line) + "\n")
            except Exception:
                pass

    def _write(self, data: bytes) -> None:
        if self.stream is None or self.day != datetime.now(UTC).date() or self.size + len(data) > self.file_bytes:
            self._close()
            self._open()
        self.stream.write(data)
        self.stream.flush()
        self.size += len(data)

    def emit(self, record: logging.LogRecord) -> None:
        if self.off_until and time.monotonic() < self.off_until:
            return
        try:
            data = (self.format(record) + "\n").encode("utf-8", "replace")
        except Exception:
            self.handleError(record)
            return
        self._safely(self._write, data)

    def close(self) -> None:
        self.acquire()
        try:
            self._close()
        finally:
            self.release()
        super().close()


# Reading


@dataclass(frozen=True)
class Line:
    at: datetime | None
    process: str
    text: str


def _backwards(path: Path) -> Iterator[bytes]:
    """The lines of ``path``, last first, read in blocks from its end."""
    with open(path, "rb") as stream:
        stream.seek(0, os.SEEK_END)
        position, rest = stream.tell(), b""
        while position > 0:
            step = min(_BLOCK, position)
            position -= step
            stream.seek(position)
            parts = (stream.read(step) + rest).split(b"\n")
            rest = parts[0]
            for part in reversed(parts[1:]):
                if part:
                    yield part
        if rest:
            yield rest


def _at(raw: bytes) -> datetime | None:
    found = _TS.match(raw)
    if found is None:
        return None
    try:
        at = datetime.fromisoformat(found[1].decode())
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def process_of(path: Path) -> str:
    """The ``<host>-<pid>`` of a file's name."""
    return path.name.removesuffix(SUFFIX).rsplit("-", 1)[0]


def read(folder: Path, since: timedelta, limit: int, keep=None) -> tuple[list[Line], bool]:
    """The newest ``limit`` lines of the files of ``folder`` written within ``since``, oldest first, that ``keep``
    (a function of a line's text, the text it returns or None to leave it out) keeps; and whether older ones were
    left out for ``limit``. A line without a time takes its file's."""
    cutoff = datetime.now(UTC) - since
    files = []
    for path in folder.glob(f"*{SUFFIX}"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime >= cutoff.timestamp():
            files.append((mtime, path))
    files.sort(reverse=True)
    newest: list[tuple[datetime, int, Line]] = []  # a heap of the newest lines kept, the oldest on top
    truncated, order = False, 0
    for mtime, path in files:
        file_at = datetime.fromtimestamp(mtime, UTC)
        process = process_of(path)
        try:
            for raw in _backwards(path):
                stamped = _at(raw)
                at = stamped or file_at
                if at < cutoff:
                    break
                if len(newest) >= limit and at <= newest[0][0]:
                    truncated = True
                    break  # what is left of this file is older still
                text = raw.decode("utf-8", "replace")
                if keep is not None:
                    text = keep(text)
                    if text is None:
                        continue
                order += 1
                entry = (at, -order, Line(stamped, process, text))  # of two at one time, the one read first is newer
                if len(newest) < limit:
                    heapq.heappush(newest, entry)
                else:
                    heapq.heapreplace(newest, entry)
                    truncated = True
        except OSError:  # pruned while read
            continue
    return [line for _, _, line in sorted(newest)], truncated
