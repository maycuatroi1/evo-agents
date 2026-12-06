"""The worker's state on this machine, under ``~/.evo/worker`` (or ``$EVO_WORKER_HOME``)."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from evo_agents.infra.files import write_atomic
from evo_agents.worker.memory_room import MEMORY_FLOOR_MB, MEMORY_STALL_MAX

DIR_MODE = 0o700
FILE_MODE = 0o600
HOME_VARIABLE = "EVO_WORKER_HOME"
JOIN_HINT = "join this machine first: `evo-agents worker join --url URL --code CODE` or `evo-agents worker register`"
# launchd tells exits apart only as 0 or not, so EVO_WORKER_REVOKED_EXIT can replace this status there.
EXIT_REVOKED = 3
REVOKED_EXIT_VARIABLE = "EVO_WORKER_REVOKED_EXIT"
# EX_TEMPFAIL of sysexits.h: neither 0 nor EXIT_REVOKED, so launchd and systemd start the updated daemon.
EXIT_UPDATED = 75
DISK_RESERVE_GB = 20.0
DISK_HEADROOM_GB = 5.0
DISK_HEADROOM_SHARE = 0.25


class WorkerStateError(Exception):
    pass


class NotJoined(WorkerStateError):
    pass


@dataclass
class WorkerConfig:
    url: str
    worker_id: int
    name: str
    projects: list[str]
    slots: int = 1
    labels: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    allow_web_terminal: bool = False
    version_locked: bool | None = None
    owner: str | None = None
    token_id: int | None = None
    joined_at: str | None = None
    repos: dict[str, dict] = field(default_factory=dict)
    checkouts: dict[str, str] = field(default_factory=dict)
    disk_reserve_gb: float = DISK_RESERVE_GB
    disk_headroom_gb: float | None = None
    memory_floor_mb: float = MEMORY_FLOOR_MB
    memory_stall_max: float = MEMORY_STALL_MAX

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data) -> WorkerConfig:
        if not isinstance(data, dict):
            raise ValueError("config.json is not a JSON object")
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        config = cls(**known)
        if not isinstance(config.url, str) or not isinstance(config.worker_id, int) or not config.name:
            raise ValueError("config.json lacks the hub URL, the worker id or the worker name")
        if not isinstance(config.projects, list) or not all(isinstance(p, str) for p in config.projects):
            raise ValueError("config.json has no list of projects")
        reserve = config.disk_reserve_gb
        if isinstance(reserve, bool) or not isinstance(reserve, int | float) or reserve < 0:
            config.disk_reserve_gb = DISK_RESERVE_GB
        headroom = config.disk_headroom_gb
        if isinstance(headroom, bool) or not isinstance(headroom, int | float | None) or (headroom or 0) < 0:
            config.disk_headroom_gb = None
        for name, default in (("memory_floor_mb", MEMORY_FLOOR_MB), ("memory_stall_max", MEMORY_STALL_MAX)):
            value = getattr(config, name)
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                setattr(config, name, default)
        return config


def disk_headroom(reserve_gb: float) -> float:
    return max(DISK_HEADROOM_GB, DISK_HEADROOM_SHARE * reserve_gb)


def dir_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.iterdir() if item.is_file()) if path.is_dir() else 0


def revoked_exit(env: Mapping[str, str]) -> int:
    try:
        value = int(env.get(REVOKED_EXIT_VARIABLE) or EXIT_REVOKED)
    except ValueError:
        return EXIT_REVOKED
    return value if 0 <= value <= 255 else EXIT_REVOKED


def default_root() -> Path:
    return Path(os.environ.get(HOME_VARIABLE) or "~/.evo/worker").expanduser()


class WorkerHome:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else default_root()
        self.config_path = self.root / "config.json"
        self.token_path = self.root / "token"
        self.log_path = self.root / "worker.log"
        self.pid_path = self.root / "daemon.pid"
        self.spool_dir = self.root / "spool"
        self.runs_dir = self.root / "runs"
        self.worktrees_dir = self.root / "worktrees"
        self.recovery_path = self.root / "recovery.jsonl"

    def ensure(self) -> None:
        for directory in (self.root, self.spool_dir, self.runs_dir, self.worktrees_dir):
            directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
            os.chmod(directory, DIR_MODE)

    def joined(self) -> bool:
        return self.config_path.exists() and self.token_path.exists()

    def save(self, config: WorkerConfig, token: str | None = None) -> None:
        self.ensure()
        if token is not None:
            write_atomic(self.token_path, token.encode() + b"\n", FILE_MODE)
        data = json.dumps(config.to_json(), indent=2, ensure_ascii=False).encode() + b"\n"
        write_atomic(self.config_path, data, FILE_MODE)

    def load_config(self) -> WorkerConfig:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotJoined(f"this machine is not a worker yet: {JOIN_HINT}") from None
        except (OSError, ValueError) as exc:
            raise WorkerStateError(f"cannot read {self.config_path} ({exc}): {JOIN_HINT}") from None
        try:
            return WorkerConfig.from_json(data)
        except (TypeError, ValueError) as exc:
            raise WorkerStateError(f"{self.config_path} is not a worker configuration ({exc}): {JOIN_HINT}") from None

    def load_token(self) -> str:
        try:
            token = self.token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            raise NotJoined(f"this machine has no worker token: {JOIN_HINT}") from None
        except OSError as exc:
            raise WorkerStateError(f"cannot read {self.token_path} ({exc})") from None
        if not token:
            raise WorkerStateError(f"{self.token_path} is empty: {JOIN_HINT}")
        return token

    def forget(self) -> None:
        for path in (self.token_path, self.config_path):
            path.unlink(missing_ok=True)

    def run_dir(self, run_id: int) -> Path:
        return self.runs_dir / str(int(run_id))

    def run_tmp(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "tmp"

    def worktree_path(self, project: str, run_id: int) -> Path:
        return self.worktrees_dir / f"{project}-{int(run_id)}"

    def save_run(self, record: dict) -> None:
        directory = self.run_dir(record["id"])
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        path = directory / "run.json"
        data = json.dumps(record, indent=2, ensure_ascii=False, default=str).encode() + b"\n"
        try:
            write_atomic(path, data, FILE_MODE)
        except OSError:
            if not path.is_file():
                raise
            compact = json.dumps(record, ensure_ascii=False, separators=(",", ":"), default=str).encode() + b"\n"
            _write_in_place(path, compact)

    def load_runs(self) -> list[dict]:
        records = []
        if not self.runs_dir.is_dir():
            return records
        for directory in sorted(self.runs_dir.iterdir()):
            with contextlib.suppress(OSError, ValueError):
                record = json.loads((directory / "run.json").read_text(encoding="utf-8"))
                if isinstance(record, dict) and isinstance(record.get("id"), int):
                    records.append(record)
        return records

    def load_run(self, run_id: int) -> dict | None:
        with contextlib.suppress(OSError, ValueError):
            record = json.loads((self.run_dir(run_id) / "run.json").read_text(encoding="utf-8"))
            if isinstance(record, dict) and record.get("id") == int(run_id):
                return record
        return None

    def decisions_path(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "decisions.jsonl"

    def browser_logins_path(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "browser-logins.jsonl"

    def pushes_path(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "pushes.jsonl"

    def note_push(self, run_id: int, repo: str, branch: str, head: str) -> None:
        directory = self.run_dir(run_id)
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        line = json.dumps({"repo": repo, "branch": branch, "head": head}) + "\n"
        with open(self.pushes_path(run_id), "a", encoding="utf-8") as handle:
            handle.write(line)

    def pushed(self, run_id: int, repo: str, branch: str) -> list[str]:
        found: list[str] = []
        with contextlib.suppress(OSError):
            for line in self.pushes_path(run_id).read_text(encoding="utf-8").splitlines():
                with contextlib.suppress(ValueError, AttributeError):
                    item = json.loads(line)
                    head = item.get("head")
                    if item.get("repo") == repo and item.get("branch") == branch and isinstance(head, str) and head:
                        found.append(head)
        return found

    def note_recovery(self, entry: dict) -> None:
        line = json.dumps({"at": datetime.now(UTC).isoformat(), **entry}) + "\n"
        fd = os.open(self.recovery_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(line)

    def conflict_path(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "push_conflict.json"

    def save_conflict(self, run_id: int, conflict: dict) -> None:
        directory = self.run_dir(run_id)
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        data = json.dumps({"run_id": int(run_id), **conflict}, indent=2, ensure_ascii=False).encode() + b"\n"
        write_atomic(self.conflict_path(run_id), data, FILE_MODE)

    def load_conflict(self, run_id: int) -> dict | None:
        with contextlib.suppress(OSError, ValueError):
            found = json.loads(self.conflict_path(run_id).read_text(encoding="utf-8"))
            if isinstance(found, dict) and found.get("run_id") == int(run_id) and isinstance(found.get("error"), str):
                return found
        return None

    def remove_run(self, run_id: int) -> None:
        shutil.rmtree(self.run_dir(run_id), ignore_errors=True)

    def agent_path(self, run_id: int) -> Path:
        return self.run_dir(run_id) / "agent.json"

    def save_agent(self, run_id: int, agent: dict) -> None:
        directory = self.run_dir(run_id)
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        data = json.dumps({"run_id": int(run_id), **agent}, indent=2, ensure_ascii=False).encode() + b"\n"
        write_atomic(self.agent_path(run_id), data, FILE_MODE)

    def load_agents(self) -> dict[int, dict]:
        found: dict[int, dict] = {}
        if not self.runs_dir.is_dir():
            return found
        for path in sorted(self.runs_dir.glob("*/agent.json")):
            with contextlib.suppress(OSError, ValueError):
                agent = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(agent, dict) and agent.get("run_id") == int(path.parent.name):
                    found[agent["run_id"]] = agent
        return found

    def remove_agent(self, run_id: int) -> None:
        self.agent_path(run_id).unlink(missing_ok=True)

    def kg_sync(self) -> list[dict]:
        from evo_agents.worker.kg_sync import shown_state

        return shown_state(self.root)

    def kg_sync_lines(self) -> list[str]:
        from evo_agents.worker.kg_sync import status_lines

        return status_lines(self.kg_sync())

    def read_pid(self) -> int | None:
        try:
            text = self.pid_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not text.isdigit():
            return None
        if not _locked(self.pid_path):
            return None
        return int(text)


def _locked(path: Path) -> bool:
    try:
        import fcntl
    except ImportError:  # pragma: no cover - not POSIX
        return False
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class PidLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None

    def acquire(self) -> bool:
        import fcntl

        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, FILE_MODE)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is None:
            return
        with contextlib.suppress(OSError):
            os.ftruncate(self.fd, 0)
        os.close(self.fd)
        self.fd = None


def _write_in_place(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(errno.ENOSPC, f"wrote {len(data) - len(view)} of {len(data)} bytes of {path.name}")
            view = view[written:]
        os.ftruncate(fd, len(data))
        os.fsync(fd)
    finally:
        os.close(fd)
