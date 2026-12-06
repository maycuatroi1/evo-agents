"""How the daemon hands a run's leases over (``evo_agents.worker.credentials.core``, docs/credentials.md): the git
configuration and environment the run's git and agent get, the masking of the values a run holds in logs and events
(``remember``, ``forget``, ``scrub``, ``redact``), and the run's unix socket, both its path and binding for the daemon and ``ask``
for the processes that talk to it. Standard library only, like ``credentials``, so git's helper starts without the
worker extra."""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import json
import os
import re
import shlex
import socket
import struct
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import urlsplit

from evo_agents.hub.client import HubError, check_url
from evo_agents.hub.credentials.core import (
    HUB_KIND,
    HUB_TOKEN_ENV,
    HUB_URL_ENV,
    KG_RUN,
    RUN_ACCESS,
    Lease,
    is_ssh_origin,
    matches,
    normalize_origin,
)
from evo_agents.hub.credentials.requests import NOTED
from evo_agents.hub.log import MASK, MIN_SECRET_LENGTH, value_lines
from evo_agents.hub.redact import redact_data
from evo_agents.worker import logs
from evo_agents.worker.home import WorkerHome

SOCKET_NAME = "cred.sock"
SOCKET_MODE = 0o600
SOCKET_TIMEOUT = 10.0  # seconds a client of the socket has to ask, and the daemon to answer
MAX_ANSWER_BYTES = 1024 * 1024
SOCKET_PATH_BYTES = 100  # a longer socket path is bound and reached from its directory: sun_path holds 104 on macOS
CONFIG_COUNT = "GIT_CONFIG_COUNT"
_SCP = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")

_held: dict[str, set[int]] = {}  # each lease value a run of this process holds -> those runs, for ``scrub``


def self_command() -> str:
    from evo_agents.kg.schedule import executable

    program = executable()
    words = " ".join(shlex.quote(part) for part in program)
    return f"PYTHONSAFEPATH=1 {words}" if program[1:2] == ["-m"] else words


def helper_command(run_id: int) -> str:
    return f"!{self_command()} worker git-credential --run {int(run_id)}"


def env_command(run_id: int) -> str:
    return f"{self_command()} worker env --run {int(run_id)}"


def https_url(origin: str) -> str:
    text = (origin or "").strip()
    scp = _SCP.match(text) if "://" not in text else None
    if scp:
        return f"https://{scp.group(1).lower()}/{scp.group(2).lstrip('/')}"
    parts = urlsplit(text)
    if parts.scheme in ("ssh", "git+ssh") and parts.hostname:
        return f"https://{parts.hostname.lower()}/{parts.path.lstrip('/')}"
    if parts.scheme in ("https", "http") and parts.hostname:
        port = f":{parts.port}" if parts.port else ""
        return f"https://{parts.hostname.lower()}{port}{parts.path}"
    return text


def _rewritten(origin: str) -> bool:
    return is_ssh_origin(origin) or urlsplit((origin or "").strip()).scheme == "http"


def covering(leases: Iterable[Lease], url: str) -> Lease | None:
    found = [lease for lease in leases if lease.is_git and lease.url_prefix and matches(lease.url_prefix, url)]
    return max(found, key=lambda lease: len(normalize_origin(lease.url_prefix or "")), default=None)


def git_config(origins: Iterable[str], leases: Sequence[Lease], helper: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    keyed: set[str] = set()
    for origin in dict.fromkeys(origins):
        if covering(leases, origin) is None:
            continue
        url = https_url(origin)
        if url not in keyed:
            keyed.add(url)
            entries += [
                (f"credential.{url}.helper", ""),  # empties the helpers the machine's configuration named before
                (f"credential.{url}.helper", helper),
                (f"credential.{url}.useHttpPath", "true"),
            ]
        if _rewritten(origin):
            entries.append((f"url.{url}.insteadOf", origin))
    return entries


def config_env(base: Mapping[str, str], entries: Sequence[tuple[str, str]]) -> dict[str, str]:
    if not entries:
        return {}
    try:
        start = max(0, int(base.get(CONFIG_COUNT) or 0))
    except ValueError:
        start = 0
    env: dict[str, str] = {}
    for offset, (key, value) in enumerate(entries):
        env[f"GIT_CONFIG_KEY_{start + offset}"] = key
        env[f"GIT_CONFIG_VALUE_{start + offset}"] = value
    env[CONFIG_COUNT] = str(start + len(entries))
    return env


def run_access_env(leases: Iterable[Lease], hub_url: str | None, *, guarded: bool) -> tuple[dict[str, str], str | None]:
    found = [lease for lease in leases if lease.kind == HUB_KIND]
    if not found:
        return {}, None
    lease = found[-1]
    if lease.provider != RUN_ACCESS or lease.env_var != HUB_TOKEN_ENV or not lease.value:
        return {}, f"the hub sent a lease of kind {HUB_KIND} that is not a run's token of {HUB_TOKEN_ENV}"
    if guarded and not lease.name.startswith(f"{KG_RUN}:"):
        return {}, "a run of the Curator or a release run never runs as its owner"
    try:
        url = check_url(hub_url or lease.base_url or "", HUB_URL_ENV)
    except HubError as exc:
        return {}, str(exc)
    return {HUB_TOKEN_ENV: lease.value, HUB_URL_ENV: url}, None


def credential_asks(home: WorkerHome, run_id: int) -> set[int]:
    found: set[int] = set()
    with contextlib.suppress(OSError):
        for line in home.decisions_path(run_id).read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                noted = json.loads(line)
                if isinstance(noted.get("id"), int) and noted.get(NOTED) is True:
                    found.add(noted["id"])
    return found


def remember(value: str, run_id: int) -> None:
    if not value or len(value) < MIN_SECRET_LENGTH:
        return
    holders = _held.setdefault(value, set())
    if not holders:
        logs.mask(value)
    holders.add(int(run_id))


def forget(run_id: int) -> None:
    for value in [value for value, holders in _held.items() if int(run_id) in holders]:
        holders = _held[value]
        holders.discard(int(run_id))
        if not holders:
            del _held[value]
            logs.unmask(value)


def run_values(run_id: int) -> list[str]:
    return [value for value, holders in _held.items() if int(run_id) in holders]


def held_values() -> list[str]:
    return list(_held)


def _masked() -> list[str]:
    found = set(_held)
    for value in _held:
        found.update(value_lines(value))
    return sorted(found, key=len, reverse=True)


def scrub(value):
    if not _held:
        return value
    return _scrub(value, _masked())


def redact(value):
    return redact_data(value, _masked())


def _scrub(value, secrets: list[str]):
    if isinstance(value, str):
        for secret in secrets:
            if secret in value:
                value = value.replace(secret, MASK)
        return value
    if isinstance(value, dict):
        return {key: _scrub(item, secrets) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(item, secrets) for item in value]
    return value


def socket_path(home: WorkerHome, run_id: int) -> Path:
    return home.run_dir(run_id) / SOCKET_NAME


def _at(path: Path, call: Callable[[str], None]) -> None:
    if len(os.fsencode(str(path))) < SOCKET_PATH_BYTES:
        call(str(path))
        return
    here = os.open(".", os.O_RDONLY)
    try:
        os.chdir(path.parent)
        call(path.name)
    finally:
        os.fchdir(here)
        os.close(here)


_libc_handle = None


def _libc():
    global _libc_handle
    if _libc_handle is None:
        _libc_handle = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        uid_pointer = ctypes.POINTER(ctypes.c_uint32)
        _libc_handle.getpeereid.argtypes = (ctypes.c_int, uid_pointer, uid_pointer)
        _libc_handle.getpeereid.restype = ctypes.c_int
    return _libc_handle


def peer_uid(sock) -> int | None:
    try:
        if hasattr(socket, "SO_PEERCRED"):  # Linux: pid, uid, gid
            data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            return struct.unpack("3i", data)[1]
        uid, gid = ctypes.c_uint32(), ctypes.c_uint32()
        if _libc().getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
            return None
        return int(uid.value)
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def bind_socket(path: Path) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        _at(path, sock.bind)
        os.chmod(path, SOCKET_MODE)
        sock.listen(16)
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock


def ask(home: WorkerHome, run_id: int, request: dict, timeout: float = SOCKET_TIMEOUT) -> dict | None:
    path = socket_path(home, run_id)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    data = b""
    try:
        _at(path, sock.connect)
        sock.sendall(json.dumps(request, separators=(",", ":")).encode() + b"\n")
        while len(data) < MAX_ANSWER_BYTES and not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    except OSError:
        return None
    finally:
        sock.close()
    try:
        answer = json.loads(data)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None
