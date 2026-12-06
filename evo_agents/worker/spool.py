"""A run's events on disk until the hub acknowledges them."""

from __future__ import annotations

import contextlib
import errno
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from evo_agents.hub.runs import core as runs
from evo_agents.infra.files import JsonFile, write_atomic

MAX_SPOOL_BYTES = 256 * 1024 * 1024
BATCH_BYTES = runs.MAX_BATCH_BYTES - 64 * 1024
FILE_MODE = 0o600
COMPACT_BYTES = 1024 * 1024


class SpoolBudget:
    def __init__(self, limit: int = MAX_SPOOL_BYTES):
        self.limit = limit
        self.used = 0

    def take(self, size: int) -> bool:
        if self.used + size > self.limit:
            return False
        self.used += size
        return True

    def give(self, size: int) -> None:
        self.used = max(0, self.used - size)


@dataclass
class _Entry:
    seq: int
    offset: int
    size: int


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def encode_event(seq: int, kind: str, body: dict, at: datetime) -> bytes:
    fitted, _ = runs.fit_event_body(body)
    event = {"seq": seq, "at": _iso(at), "kind": kind, "body": fitted}
    return json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def _write_all(fd: int, line: bytes, offset: int) -> None:
    view = memoryview(line)
    try:
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(errno.ENOSPC, f"wrote {len(line) - len(view)} of {len(line)} bytes of an event")
            view = view[written:]
    except OSError:
        with contextlib.suppress(OSError):
            os.ftruncate(fd, offset)
        raise


class Spool:
    def __init__(self, directory: Path, run_id: int, budget: SpoolBudget):
        self.run_id = int(run_id)
        self.path = Path(directory) / f"{self.run_id}.jsonl"
        self.ack_path = Path(directory) / f"{self.run_id}.ack"
        self.end_path = Path(directory) / f"{self.run_id}.end"
        self.budget = budget
        self.entries: list[_Entry] = []
        self.ack_seq = 0
        self.last_seq = 0
        self.dropped = 0
        self.dropped_total = 0
        self._head = 0
        self._load()

    def _load(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            data = JsonFile(self.ack_path).read_object()
            self.ack_seq = int(data.get("ack_seq", 0))
            self.last_seq = max(self.ack_seq, int(data.get("last_seq", 0)))
        try:
            handle = open(self.path, "rb")
        except FileNotFoundError:
            return
        with handle:
            offset = 0
            for line in handle:
                size = len(line)
                try:
                    seq = int(json.loads(line)["seq"])
                except (ValueError, KeyError, TypeError):
                    break  # a line cut by a crash ends what can be sent
                if not line.endswith(b"\n"):
                    break
                if seq > self.ack_seq:
                    if self.entries and seq != self.entries[-1].seq + 1:
                        break
                    self.entries.append(_Entry(seq, offset, size))
                    self.budget.take(size)
                else:
                    self._head = offset + size
                self.last_seq = max(self.last_seq, seq)
                offset += size
        if self.entries:
            self.last_seq = self.entries[-1].seq
        self._truncate_after_entries()

    def _truncate_after_entries(self) -> None:
        end = self.entries[-1].offset + self.entries[-1].size if self.entries else self._head
        with contextlib.suppress(OSError):
            if self.path.stat().st_size > end:
                os.truncate(self.path, end)

    @property
    def pending(self) -> int:
        return len(self.entries)

    def append(self, kind: str, body: dict, at: datetime | None = None) -> int | None:
        at = at or datetime.now(UTC)
        if self.dropped:
            note = {"text": f"{self.dropped} event(s) of this run were dropped: the worker's spool was full"}
            line = encode_event(self.last_seq + 1, "system", {**note, "dropped": self.dropped}, at)
            if not self._write(line):
                self.dropped += 1
                self.dropped_total += 1
                return None
            self.dropped = 0
        line = encode_event(self.last_seq + 1, kind, body, at)
        if not self._write(line):
            self.dropped += 1
            self.dropped_total += 1
            return None
        return self.last_seq

    def _write(self, line: bytes) -> bool:
        if not self.budget.take(len(line)):
            return False
        seq = self.last_seq + 1
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, FILE_MODE)
        except OSError:
            self.budget.give(len(line))
            raise
        try:
            offset = os.fstat(fd).st_size
            _write_all(fd, line, offset)
        except OSError:
            self.budget.give(len(line))
            raise
        finally:
            os.close(fd)
        self.entries.append(_Entry(seq, offset, len(line)))
        self.last_seq = seq
        return True

    def batch(self, max_events: int = runs.MAX_BATCH_EVENTS, max_bytes: int = BATCH_BYTES) -> list[dict]:
        chosen: list[_Entry] = []
        total = 0
        for entry in self.entries:
            if len(chosen) >= max_events or (chosen and total + entry.size > max_bytes):
                break
            chosen.append(entry)
            total += entry.size
        if not chosen:
            return []
        events = []
        with open(self.path, "rb") as handle:
            for entry in chosen:
                handle.seek(entry.offset)
                events.append(json.loads(handle.read(entry.size)))
        return events

    def acknowledge(self, ack_seq: int) -> int:
        if ack_seq <= self.ack_seq:
            return 0
        done = [entry for entry in self.entries if entry.seq <= ack_seq]
        self.entries = self.entries[len(done) :]
        for entry in done:
            self.budget.give(entry.size)
        if done:
            self._head = done[-1].offset + done[-1].size
        self.ack_seq = min(ack_seq, self.last_seq)
        self._save_ack()
        self._compact()
        return len(done)

    def _save_ack(self) -> None:
        data = json.dumps({"ack_seq": self.ack_seq, "last_seq": self.last_seq}).encode() + b"\n"
        write_atomic(self.ack_path, data, FILE_MODE)

    def _compact(self) -> None:
        if not self.entries:
            with contextlib.suppress(FileNotFoundError):
                os.truncate(self.path, 0)
            self._head = 0
            return
        if self._head < COMPACT_BYTES or self._head * 2 < self.entries[-1].offset + self.entries[-1].size:
            return
        with open(self.path, "rb") as handle:
            handle.seek(self._head)
            rest = handle.read()
        write_atomic(self.path, rest, FILE_MODE)
        shift = self._head
        for entry in self.entries:
            entry.offset -= shift
        self._head = 0

    def drop_all(self) -> None:
        for entry in self.entries:
            self.budget.give(entry.size)
        self.entries = []
        self.ack_seq = self.last_seq
        self._save_ack()
        self._compact()

    def save_end(self, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        write_atomic(self.end_path, data, FILE_MODE)

    def load_end(self) -> dict | None:
        body = JsonFile(self.end_path).read_object()
        return body if isinstance(body.get("state"), str) else None

    def clear_end(self) -> None:
        self.end_path.unlink(missing_ok=True)

    def remove(self) -> None:
        self.drop_all()
        for path in (self.path, self.ack_path, self.end_path):
            path.unlink(missing_ok=True)


def leftover_runs(directory: Path) -> list[int]:
    found = set()
    with contextlib.suppress(OSError):
        for path in Path(directory).iterdir():
            if path.suffix in (".jsonl", ".ack", ".end") and path.stem.isdigit():
                found.add(int(path.stem))
    return sorted(found)
