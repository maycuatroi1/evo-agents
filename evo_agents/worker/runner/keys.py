"""The private keys a run leaves under ``~/.ssh`` (docs/workers.md, "Keys a run leaves").

An agent runs as the worker's user, so a ``ssh-keygen`` it runs writes into the same ``~/.ssh`` every worker of the
user reads, and the doctor of each of them then finds a key that opens without a passphrase (``ssh-private-key``,
high): a node of a pool takes no run until its next clean report. So the run notes what ``~/.ssh`` holds when it starts
(``Snapshot.taken``, kept in the run's directory so a daemon that restarts reads the same one), and when it is over on
this worker (ended, parked, or left) moves each private key that came after into ``~/.evo/keys-of-runs/run-<id>``
(mode 0700, which no cleanup deletes), its public key beside it, with a ``moved.json`` naming where each was. A file
``~/.ssh`` held when the run started is never touched, nor one changed after it started that was there before.

Two runs of the machine at once share ``~/.ssh``: a key that came while both ran goes with the one that is over first.
The doctor names each run whose keys it finds there (``ssh-key-of-run``, medium). Standard library only; nothing here
reads a key past its first bytes, and nothing prints one.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from evo_agents.infra.files import replace

KEYS_DIR = Path(".evo") / "keys-of-runs"  # under the home: one directory for each run, never removed by the worker
MANIFEST = "moved.json"  # in each run's directory: the keys moved there and where each was
SNAPSHOT = "ssh-before.json"  # in the run's directory (``WorkerHome.run_dir``)
KEY_HEADER = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")  # as ``doctor.KEY_HEADER``
KEY_HEAD_BYTES = 4096
MAX_FILES = 500  # files of ~/.ssh looked at, as the doctor's MAX_SSH_FILES
DIR_MODE = 0o700
# The kernel stamps a file's ctime with a coarse clock, a tick behind time.time_ns(): the snapshot's time is this much
# earlier, so a key made right after it still counts. A file made in between is in the snapshot's files anyway.
CLOCK_SLACK_NS = 2_000_000_000


def ssh_dir(env: Mapping[str, str]) -> Path:
    """The ``~/.ssh`` the doctor reads: under HOME of ``env``, else this user's home."""
    return (Path(env["HOME"]) if env.get("HOME") else Path.home()) / ".ssh"


def keys_root(env: Mapping[str, str]) -> Path:
    """``~/.evo/keys-of-runs`` of the home of ``env``."""
    return (Path(env["HOME"]) if env.get("HOME") else Path.home()) / KEYS_DIR


def run_keys_dir(root: Path, run_id: int) -> Path:
    return root / f"run-{int(run_id)}"


def _files(root: Path) -> dict[str, int]:
    """{path relative to ``root``: inode} of the files under it, at most MAX_FILES."""
    found: dict[str, int] = {}
    if not root.is_dir():
        return found
    for directory, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if len(found) >= MAX_FILES:
                return found
            path = Path(directory) / name
            try:
                info = path.lstat()
            except OSError:
                continue
            found[str(path.relative_to(root))] = info.st_ino
    return found


def is_private_key(path: Path) -> bool:
    """Whether ``path`` is a regular file that starts as a private key does (its first KEY_HEAD_BYTES)."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with open(path, "rb") as handle:
            return bool(KEY_HEADER.search(handle.read(KEY_HEAD_BYTES)))
    except OSError:
        return False


@dataclass(frozen=True)
class Snapshot:
    """What ``~/.ssh`` held when a run started: each file and its inode, and the time (ns since the epoch)."""

    started_ns: int
    files: dict[str, int]

    @classmethod
    def taken(cls, run_dir: Path, ssh: Path) -> Snapshot:
        """The run's snapshot kept in ``run_dir``, or one taken of ``ssh`` now and kept there."""
        path = run_dir / SNAPSHOT
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(int(data["started_ns"]), {str(k): int(v) for k, v in dict(data["files"]).items()})
        except (OSError, ValueError, KeyError, TypeError):
            pass
        snapshot = cls(time.time_ns() - CLOCK_SLACK_NS, _files(ssh))
        try:
            run_dir.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
            path.write_text(json.dumps({"started_ns": snapshot.started_ns, "files": snapshot.files}), encoding="utf-8")
        except OSError:
            pass
        return snapshot

    def new_keys(self, ssh: Path) -> list[Path]:
        """The private keys under ``ssh`` that came after the snapshot: at a path it did not hold, and changed (ctime)
        since it was taken; never a file it held."""
        found = []
        for relative, _inode in sorted(_files(ssh).items()):
            if relative in self.files or relative.endswith(".pub"):
                continue
            path = ssh / relative
            try:
                if path.lstat().st_ctime_ns < self.started_ns:
                    continue
            except OSError:
                continue
            if is_private_key(path):
                found.append(path)
        return found


@dataclass(frozen=True)
class Moved:
    source: Path
    target: Path


def _free(target: Path) -> Path:
    if not target.exists():
        return target
    for number in range(1, 1000):
        candidate = target.with_name(f"{target.name}.{number}")
        if not candidate.exists():
            return candidate
    raise OSError(f"no free name for {target.name} in {target.parent}")


def move_keys(snapshot: Snapshot, ssh: Path, root: Path, run_id: int) -> list[Moved]:
    """Move each private key of ``ssh`` the run made (``Snapshot.new_keys``) into the run's directory under ``root``,
    mode 0700, with its ``.pub`` when that came after the snapshot too, and add them to its MANIFEST; what moved."""
    keys = snapshot.new_keys(ssh)
    if not keys:
        return []
    target_dir = run_keys_dir(root, run_id)
    for directory in (root, target_dir):
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        os.chmod(directory, DIR_MODE)
    moved: list[Moved] = []
    for key in keys:
        relative = key.relative_to(ssh)
        target = _free(target_dir / str(relative).replace(os.sep, "__"))
        replace(key, target)
        moved.append(Moved(key, target))
        public = key.with_name(key.name + ".pub")
        if str(relative) + ".pub" not in snapshot.files and public.is_file() and not public.is_symlink():
            public_target = _free(target.with_name(target.name + ".pub"))
            replace(public, public_target)
            moved.append(Moved(public, public_target))
    _note(target_dir, run_id, moved)
    return moved


def _note(target_dir: Path, run_id: int, moved: list[Moved]) -> None:
    path = target_dir / MANIFEST
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("moved") or []
    except (OSError, ValueError, AttributeError):
        entries = []
    entries += [{"from": str(item.source), "to": item.target.name} for item in moved]
    body = {"run_id": int(run_id), "moved": entries}
    path.write_text(json.dumps(body, indent=1), encoding="utf-8")
    os.chmod(path, 0o600)


@dataclass(frozen=True)
class LeftKeys:
    """The keys a run left that the worker moved: the run, its directory and where each key was."""

    run_id: int
    directory: Path
    sources: tuple[str, ...]


def left_keys(root: Path) -> list[LeftKeys]:
    """The private keys moved under ``root``, by run, oldest run first; a directory that holds none is left out."""
    found: list[LeftKeys] = []
    if not root.is_dir():
        return found
    for directory in sorted(root.iterdir()):
        match = re.fullmatch(r"run-(\d+)", directory.name)
        if not match or not directory.is_dir():
            continue
        try:
            entries = json.loads((directory / MANIFEST).read_text(encoding="utf-8")).get("moved") or []
        except (OSError, ValueError, AttributeError):
            entries = []
        sources = tuple(
            str(entry.get("from"))
            for entry in entries
            if isinstance(entry, dict) and is_private_key(directory / str(entry.get("to")))
        )
        if sources:
            found.append(LeftKeys(int(match.group(1)), directory, sources))
    found.sort(key=lambda item: item.run_id)
    return found
