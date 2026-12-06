"""Reads an uploaded archive (.zip, .tar, .tar.gz, .tgz) entry by entry in a fixed order, never unpacking it to disk,
and counts each entry it refuses by reason."""

from __future__ import annotations

import calendar
import re
import shutil
import stat
import tarfile
import tempfile
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from evo_agents.kg.ids import epoch_to_iso

GiB = 1024**3
MAX_TOTAL = 100 * GiB
MAX_ENTRIES = 200_000
MAX_RATIO = 100.0
MIN_RATIO_BYTES = 1024 * 1024
MAX_DEPTH = 2
MAX_NOTED = 200
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar", ".zip")
UTF8_FLAG = 0x800
ENCRYPTED_FLAG = 0x1
SPOOL_CHUNK = 1024 * 1024
DRIVE = re.compile(r"^[A-Za-z]:")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Limits:
    max_total: int = MAX_TOTAL
    max_entries: int = MAX_ENTRIES
    max_ratio: float = MAX_RATIO
    max_depth: int = MAX_DEPTH


@dataclass
class _Walk:
    limits: Limits
    skipped: Counter
    spool: Path
    noted: list | None = None
    entries: int = 0
    total: int = 0
    seen: set[str] = field(default_factory=set)

    def skip(self, reason: str, path: str) -> None:
        self.skipped[reason] += 1
        if self.noted is not None and len(self.noted) < MAX_NOTED:
            self.noted.append({"path": path, "reason": reason})


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    mtime: str
    _opener: object

    def open(self) -> BinaryIO:
        return self._opener()

    def read(self, limit: int) -> bytes | None:
        if self.size > limit:
            return None
        with self.open() as handle:
            data = handle.read(limit + 1)
        return None if len(data) > limit else data


def archive_kind(name: str) -> str | None:
    lower = name.lower()
    return next((suffix for suffix in ARCHIVE_SUFFIXES if lower.endswith(suffix)), None)


def safe_path(name: str) -> str | None:
    name = unicodedata.normalize("NFC", name.replace("\\", "/"))
    if name.startswith("/") or DRIVE.match(name) or CONTROL.search(name):
        return None
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & UTF8_FLAG:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _zip_time(info: zipfile.ZipInfo) -> str:
    try:
        return epoch_to_iso(calendar.timegm((*info.date_time, 0, 0, 0)))
    except (OverflowError, ValueError):
        return epoch_to_iso(0)


def _take(walk: _Walk, path: str, size: int) -> bool:
    if path in walk.seen:
        walk.skip("duplicate", path)
        return False
    if walk.entries >= walk.limits.max_entries:
        walk.skip("too_many_entries", path)
        return False
    if walk.total + size > walk.limits.max_total:
        walk.skip("total_size", path)
        return False
    walk.seen.add(path)
    walk.entries += 1
    walk.total += size
    return True


def _zip_problem(info: zipfile.ZipInfo, limits: Limits) -> str | None:
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode):
        return "device"
    if info.flag_bits & ENCRYPTED_FLAG:
        return "encrypted"
    if info.file_size > MIN_RATIO_BYTES and info.file_size > limits.max_ratio * max(info.compress_size, 1):
        return "ratio"
    return None


def _tar_problem(member: tarfile.TarInfo) -> str | None:
    if member.issym():
        return "symlink"
    if member.islnk():
        return "link"
    if member.ischr() or member.isblk() or member.isfifo():
        return "device"
    if not member.isfile():
        return "device"
    return None


def _nested(walk: _Walk, entry: Entry, depth: int) -> Iterator[Entry]:
    if depth > walk.limits.max_depth:
        walk.skip("depth", entry.path)
        return
    if not _take(walk, entry.path, 0):
        return
    walk.entries -= 1
    # closed before it is read again by name: Windows cannot open a NamedTemporaryFile a second time while it is open
    handle, name = tempfile.mkstemp(dir=walk.spool, suffix=archive_kind(entry.path))
    spooled = Path(name)
    try:
        try:
            with open(handle, "wb") as out, entry.open() as source:
                shutil.copyfileobj(source, out, SPOOL_CHUNK)
        except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError):
            walk.skip("corrupt", entry.path)
            return
        yield from _archive(walk, spooled, entry.path, depth)
    finally:
        spooled.unlink(missing_ok=True)


def _zip_entries(walk: _Walk, path: Path, prefix: str) -> Iterator[tuple[Entry, bool]]:
    with zipfile.ZipFile(path) as archive:
        for info in sorted(archive.infolist(), key=lambda found: found.header_offset):
            if info.is_dir():
                continue
            raw = zip_name(info)
            name = safe_path(raw)
            problem = "unsafe_path" if name is None else _zip_problem(info, walk.limits)
            if problem:
                walk.skip(problem, prefix + (name or raw))
                continue
            entry = Entry(prefix + name, info.file_size, _zip_time(info), lambda info=info: archive.open(info))
            yield entry, archive_kind(name) is not None


def _tar_entries(walk: _Walk, path: Path, prefix: str) -> Iterator[tuple[Entry, bool]]:
    with tarfile.open(path, "r|*") as archive:
        for member in archive:
            if member.isdir():
                continue
            name = safe_path(member.name)
            problem = "unsafe_path" if name is None else _tar_problem(member)
            if problem:
                walk.skip(problem, prefix + (name or member.name))
                continue
            mtime = epoch_to_iso(max(0, int(member.mtime))) if member.mtime else epoch_to_iso(0)
            entry = Entry(prefix + name, member.size, mtime, lambda member=member: archive.extractfile(member))
            yield entry, archive_kind(name) is not None


def _archive(walk: _Walk, path: Path, inside: str, depth: int) -> Iterator[Entry]:
    prefix = f"{inside}/" if inside else ""
    reader = _zip_entries if zipfile.is_zipfile(path) else _tar_entries
    try:
        for entry, nested in reader(walk, path, prefix):
            if nested:
                yield from _nested(walk, entry, depth + 1)
            elif _take(walk, entry.path, entry.size):
                yield entry
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, RuntimeError):
        walk.skip("corrupt", inside or "(archive)")


def walk(
    path: Path,
    skipped: Counter,
    *,
    limits: Limits | None = None,
    spool: Path | None = None,
    noted: list | None = None,
) -> Iterator[Entry]:
    state = _Walk(limits or Limits(), skipped, Path(spool or tempfile.gettempdir()), noted)
    yield from _archive(state, path, "", 0)


__all__ = ["ARCHIVE_SUFFIXES", "MAX_NOTED", "Entry", "Limits", "archive_kind", "safe_path", "walk", "zip_name"]
