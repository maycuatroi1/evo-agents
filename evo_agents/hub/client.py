"""The hub client behind ``evo-agents hub login``, ``logout``, ``whoami``, ``token`` and ``admin``.

Standard library only, but for the harness.yaml read through ``evo_agents.harness`` (PyYAML, the core package's only
dependency) when there is one. A login lives in a directory, mode 0700, where ``config.json`` holds ``{url, login}``
and ``token`` the machine token, both files 0600. One machine keeps a login per hub: ``hub login --url`` writes the
login of a hub into the directory that already holds that hub's login, else into ~/.evo/hub when it holds none, else
into a new ~/.evo/hub-HOST (``login_dir``), so a second hub's login keeps the first. A command signs in with, first
to last: EVO_HUB_TOKEN with EVO_HUB_URL (below); the login of $EVO_HUB_HOME when it is set; inside a harness whose
harness.yaml names ``hub: {url: https://agents.northwind.example}``, the login whose URL is exactly that one after
``check_url`` (``harness_hub_url``), and no other: with none, NotSignedIn names the ``hub login --url`` to run; else
the login of ~/.evo/hub. A harness without ``hub.url`` signs in as it did before it had one. The harness is the one at
or above CLAUDE_PROJECT_DIR, the directory a hook names (``look_from``) or the current directory.
Each file is written to a temporary file in the same directory, flushed to disk and renamed over the old one, so a
crash leaves the old file or the new one, never half a token. EVO_HUB_TOKEN and EVO_HUB_URL, both set, come before any
login on disk (``env_credentials``): the worker daemon sets them for the agent of a run its owner lets run as them
(``docs/credentials.md``, "A run that runs as its owner"), so ``evo-agents hub ...`` in that run acts as the owner
with no login on the worker; ``hub logout`` leaves them, and the login on disk, alone.

Requests carry the token as a Bearer header and never follow a redirect, which would hand the header to whatever
host the redirect names. A hub URL must be https, or http to a loopback address for local runs. Every request has
a timeout, and a hub or a GitHub that does not answer is an error naming its URL.

``Connections`` keeps HTTP(S) connections to hubs open between requests, for callers that send many small ones, such
as ``evo-agents hub mcp`` (``evo_agents.hub.mcp.proxy``): a TLS handshake costs more than the request itself. It sends
the same requests ``_send`` does, answers and fails the same way, and falls back to ``_send`` when a proxy is
configured for the hub.

Sign-in is GitHub's device flow: the CLI asks GitHub for a user code, the person enters it at the verification
URL, and the CLI polls until GitHub hands over a token, honouring ``interval`` and adding SLOW_DOWN_STEP seconds on
every ``slow_down``. The client id comes from the hub (GET /v1/auth/config). GitHub's own URL comes from
EVO_HUB_GITHUB_URL (default https://github.com), never from the hub, so a hub cannot send the person to a sign-in
page of its choosing. The GitHub token goes to the hub once, which trades it for a hub token, and is not kept.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import http.client
import json
import os
import select
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from evo_agents import __version__
from evo_agents.hub.api import paths
from evo_agents.hub.credentials.core import HUB_TOKEN_ENV, HUB_URL_ENV
from evo_agents.infra.files import write_private

DEFAULT_GITHUB_URL = "https://github.com"
GITHUB_URL_VARIABLE = "EVO_HUB_GITHUB_URL"
TIMEOUT = 30.0  # seconds for one HTTP request
DEVICE_SCOPE = "read:user"  # reading the login needs nothing more
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_INTERVAL = 5  # seconds between polls when GitHub does not say
SLOW_DOWN_STEP = 5  # seconds added to the interval on every slow_down
POLL_FAILURES = 3  # network failures in a row while polling before giving up
# The exit statuses of evo-agents (docs/hub.md, "Exit status"), as sysexits.h names the last two. evo-cli reads 2 with
# argparse's "invalid choice" or "unrecognized arguments" as an evo-agents too old for the command it ran.
EXIT_FAILED = 1  # any other failure: the hub refused the request, a file could not be read, ...
EXIT_USAGE = 2  # the command line is wrong (argparse's own status)
EXIT_UNAVAILABLE = 69  # the hub or the network could not be reached (EX_UNAVAILABLE)
EXIT_TEMPFAIL = 75  # the hub answered 5xx or 429: try again later (EX_TEMPFAIL)
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
IDLE_TIMEOUT = 30.0  # seconds a kept-alive connection may wait unused before it is closed rather than reused
MAX_IDLE = 8  # kept-alive connections per hub
DIR_MODE = 0o700
FILE_MODE = 0o600
LOGIN_HINT = "run `evo-agents hub login --url URL`"
HOME_VARIABLE = "EVO_HUB_HOME"  # the directory of the login, instead of ~/.evo/hub
# A token and its hub that come before any login on disk, both set: a run's own token (evr_...) as its daemon sets them
TOKEN_VARIABLE = HUB_TOKEN_ENV
URL_VARIABLE = HUB_URL_ENV
TRANSIENT = frozenset({408, 429, 502, 503, 504})  # answers that may not come again


class HubError(Exception):
    """A request failed; ``str`` is a sentence for the person at the terminal."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None, payload=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.payload = payload  # the hub's JSON error body, such as the current version a 409 carries

    @property
    def from_hub(self) -> bool:
        """The answer is the hub's own error, ``{error, message}`` (``evo_agents.hub.server.errors``), and not a page
        of a proxy in front of it."""
        return (
            isinstance(self.code, str)
            and isinstance(self.payload, dict)
            and isinstance(self.payload.get("message"), str)
        )


class NotSignedIn(HubError):
    pass


class Unreachable(HubError):
    """The hub did not answer: it could not be reached, or no answer came in time. ``refused`` when the connection
    was refused, so the request was never sent and sending it again cannot do anything twice."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


def exit_status(exc: HubError) -> int:
    """The exit status of a command that failed with ``exc``: EXIT_UNAVAILABLE when the hub or the network could not
    be reached, EXIT_TEMPFAIL when the hub (or GitHub) answered 5xx or 429, EXIT_FAILED for any other refusal."""
    if isinstance(exc, Unreachable):
        return EXIT_UNAVAILABLE
    if exc.status is not None and (exc.status >= 500 or exc.status == 429):
        return EXIT_TEMPFAIL
    return EXIT_FAILED


def transient(exc: HubError) -> bool:
    """Whether the failure may pass: sending the same request again later may succeed. That is no answer, a 408, 429,
    502, 503 or 504, or a 404 that is not the hub's own: the proxy in front of a hub answers 502 or 404 for a moment
    while the hub is redeployed."""
    return isinstance(exc, Unreachable) or exc.status in TRANSIENT or (exc.status == 404 and not exc.from_hub)


@dataclass(frozen=True)
class Credentials:
    url: str
    login: str  # empty for those of TOKEN_VARIABLE, which name no login: GET /v1/auth/whoami says it
    token: str
    run: int | None = None  # a worker token's, for the agent of this run (``evo_agents.hub.mcp.proxy``)
    from_env: bool = False  # read from TOKEN_VARIABLE and URL_VARIABLE, not from a login directory
    source: str = field(default="", compare=False)  # where the login came from, as ``hub whoami`` says it

    def __repr__(self) -> str:  # the token stays out of tracebacks
        run = "" if self.run is None else f", run={self.run}"
        source = f", from {TOKEN_VARIABLE}" if self.from_env else ""
        return f"Credentials(url={self.url!r}, login={self.login!r}{run}{source})"


def hub_dir() -> Path:
    """The login directory a command uses: ``$EVO_HUB_HOME`` with ``~`` expanded when it is set (a blank value is
    unset), else the directory of the login of the harness's ``hub.url`` (``login_dir``), else ``~/.evo/hub``. A
    relative EVO_HUB_HOME raises HubError: hooks and the MCP proxy start in whatever directory the session is in, so a
    relative login directory would move with it, into a checkout perhaps."""
    return _selected()[0]


def _home_variable() -> Path | None:
    value = os.environ.get(HOME_VARIABLE, "").strip()
    if not value:
        return None
    directory = Path(value).expanduser()
    if not directory.is_absolute():
        raise HubError(f"{HOME_VARIABLE} must be an absolute path or start with ~/, not {value!r}")
    return directory


def _selected() -> tuple[Path, str, str | None]:
    """The login directory, where it was chosen from, and the hub URL the harness asks for (None unless it does)."""
    directory = _home_variable()
    if directory is not None:
        return directory, f"{HOME_VARIABLE} ({directory})", None
    named = harness_hub_url()
    if named is not None:
        url, manifest = named
        directory = login_dir(url)
        return directory, f"hub.url of {manifest} ({directory})", url
    directory = Path.home() / ".evo" / "hub"
    return directory, str(directory), None


_start: Path | None = None  # where a hook's session is (``look_from``), before CLAUDE_PROJECT_DIR and the cwd


def look_from(directory: Path | str | None) -> None:
    """Look for the harness, and so its ``hub.url``, at or above ``directory`` from now on; None goes back to
    CLAUDE_PROJECT_DIR, else the current directory. A hook calls it with the session's directory."""
    global _start
    _start = Path(directory) if directory else None


def _harness_start() -> Path:
    if _start is not None:
        return _start
    project = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(project) if project and os.path.isabs(project) else Path.cwd()


def harness_hub_url(start: Path | None = None) -> tuple[str, Path] | None:
    """The ``hub.url`` of the harness.yaml at or above ``start`` (default ``_harness_start``), as ``check_url``
    gives it, with that harness.yaml; None when there is no harness.yaml, it cannot be read, or it names no
    ``hub.url``, so that harness signs in as before. A ``hub.url`` ``check_url`` refuses raises HubError rather than
    falling back to another hub's login."""
    try:
        here = (start or _harness_start()).expanduser().resolve()
    except OSError:
        return None
    for candidate in (here, *here.parents):
        manifest = candidate / "harness.yaml"
        if manifest.is_file():
            break
    else:
        return None
    try:
        stat = manifest.stat()
    except OSError:
        return None
    url = _manifest_hub_url(manifest, stat.st_mtime_ns, stat.st_size)
    return None if url is None else (check_url(url, f"hub.url in {manifest}"), manifest)


@functools.lru_cache(maxsize=8)
def _manifest_hub_url(manifest: Path, mtime_ns: int, size: int) -> str | None:
    """The ``hub.url`` string of ``manifest``, read once per version of the file (a hook asks many times)."""
    from evo_agents.harness import load_yaml  # PyYAML, imported only where there is a harness.yaml

    try:
        data = load_yaml(manifest)
    except Exception:  # noqa: BLE001 - an unreadable harness.yaml leaves the sign-in as it was before hub.url
        return None
    hub = data.get("hub") if isinstance(data, dict) else None
    url = hub.get("url") if isinstance(hub, dict) else None
    return url if isinstance(url, str) and url.strip() else None


def _saved_url(directory: Path) -> str | None:
    """The hub URL of the login in ``directory`` as ``check_url`` gives it; None when it holds none or a bad one."""
    try:
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        return check_url(config["url"]) if isinstance(config, dict) and isinstance(config.get("url"), str) else None
    except (OSError, ValueError, HubError):
        return None


def _host_dir_name(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    name = f"hub-{parts.hostname}" + (f"-{parts.port}" if parts.port else "")
    return "".join(ch if ch.isalnum() or ch in ".-" else "-" for ch in name)


def login_dir(url: str) -> Path:
    """The directory of this machine's login to the hub at ``url`` (as ``check_url`` gives it): the one among
    ``~/.evo/hub`` and ``~/.evo/hub-*`` whose saved URL is exactly ``url``; else where ``hub login --url`` puts it,
    ``~/.evo/hub`` when that holds no login, else ``~/.evo/hub-HOST`` (with ``-2``, ``-3``... when that one holds
    another hub's), so no login of another hub is overwritten."""
    home = Path.home() / ".evo"
    default = home / "hub"
    for directory in (default, *sorted(home.glob("hub-*"))):
        if _saved_url(directory) == url:
            return directory
    if not (default / "config.json").is_file():
        return default
    name, number = _host_dir_name(url), 1
    while True:
        directory = home / (name if number == 1 else f"{name}-{number}")
        if not (directory / "config.json").is_file():
            return directory
        number += 1


def login_target(url: str) -> Path:
    """Where ``hub login --url`` saves the login of ``url``: ``$EVO_HUB_HOME`` when it is set, else ``login_dir``."""
    return _home_variable() or login_dir(url)


def check_url(url: str, what: str = "the hub URL") -> str:
    """``url`` without a trailing slash; https, or http to a loopback address. Raises HubError otherwise."""
    url = (url or "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise HubError(f"{what} must look like https://hub.example.org, not {url!r}")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK:
        raise HubError(f"{what} must use https: a token sent to {parts.hostname} over http can be read on the way")
    return url


# Credentials on disk


def _private_dir(directory: Path | None = None) -> Path:
    directory = directory or hub_dir()
    directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    os.chmod(directory, DIR_MODE)  # mkdir's mode goes through the umask, and an older directory may be wider
    return directory


def save_credentials(url: str, login: str, token: str, directory: Path | None = None) -> Path:
    """Save the login of the hub at ``url`` in ``directory`` (default ``hub_dir``). config.json takes the URL and the
    token together in one atomic write, which is what ``credentials_in`` reads, so a Ctrl-C at any point leaves the
    old login or the new one, never the token of one hub beside the URL of another. ``token`` is written after it, a
    copy for scripts that read it."""
    directory = _private_dir(directory)
    saved = {"url": url, "login": login, "token": token}
    write_private(directory / "config.json", json.dumps(saved, indent=2).encode() + b"\n")
    write_private(directory / "token", token.encode() + b"\n")
    return directory


def env_credentials(environ: Mapping[str, str] | None = None) -> Credentials | None:
    """The token of TOKEN_VARIABLE for the hub of URL_VARIABLE when both are set and not blank, as the worker daemon
    sets them for the agent of a run that runs as its owner; None when either is unset or blank. A URL ``check_url``
    refuses raises HubError: the token never goes over plain http to another host."""
    environ = os.environ if environ is None else environ
    token, url = environ.get(TOKEN_VARIABLE, "").strip(), environ.get(URL_VARIABLE, "").strip()
    if not token or not url:
        return None
    return Credentials(check_url(url, URL_VARIABLE), "", token, from_env=True)


def load_credentials() -> Credentials:
    """What a command signs in with: ``env_credentials`` when both variables are set, else the login of ``hub_dir``
    (``saved_credentials``). Raises NotSignedIn when there is neither."""
    found = env_credentials()
    if found is not None:
        return replace(found, source=f"{TOKEN_VARIABLE} and {URL_VARIABLE}")
    return saved_credentials()


def saved_credentials() -> Credentials:
    """The login ``evo-agents hub login`` saved in ``hub_dir``, whatever TOKEN_VARIABLE says. Inside a harness whose
    harness.yaml names ``hub.url``, only the login of exactly that URL: NotSignedIn, naming the login command,
    when the machine has none, so no token goes to a hub it was not issued by."""
    directory, source, wanted = _selected()
    if wanted is None:
        return replace(credentials_in(directory), source=source)
    hint = (
        f"this harness's hub.url is {wanted} and this machine has no login for it: "
        f"run `evo-agents hub login --url {wanted}`"
    )
    try:
        found = credentials_in(directory)
    except NotSignedIn:
        raise NotSignedIn(f"not signed in to a hub: {hint}") from None
    if found.url.strip().rstrip("/") != wanted:  # login_dir matched it; a login rewritten since must not answer for it
        raise NotSignedIn(f"not signed in to a hub: {hint}")
    return replace(found, url=wanted, source=source)


def login_dirs() -> list[Path]:
    """Every login directory of this machine, ``hub_dir`` first: ``~/.evo/hub`` and each ``~/.evo/hub-*`` that holds
    a ``config.json``, as a harness on another hub names one in EVO_HUB_HOME (``evo-agents hub inbox`` reads them all)."""
    home = Path.home() / ".evo"
    found = [hub_dir(), home / "hub", *sorted(home.glob("hub-*"))]
    seen: set[Path] = set()
    dirs = []
    for directory in found:
        resolved = directory.expanduser().resolve()
        if resolved not in seen and (directory / "config.json").is_file():
            seen.add(resolved)
            dirs.append(directory)
    return dirs


def credentials_in(directory: Path) -> Credentials:
    """The login saved in ``directory``; NotSignedIn when it holds none. The token is config.json's, written with its
    URL (``save_credentials``), else the file ``token`` beside a config.json that holds none, as an older release or a
    script writes them."""
    try:
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        token = config.get("token") if isinstance(config, dict) else None
        if not isinstance(token, str) or not token.strip():
            token = (directory / "token").read_text(encoding="utf-8")
        token = token.strip()
    except FileNotFoundError:
        raise NotSignedIn(f"not signed in to a hub: {LOGIN_HINT}") from None
    except (OSError, ValueError) as exc:
        raise HubError(f"cannot read the credentials in {directory} ({exc}): {LOGIN_HINT}") from None
    url, login = (config.get("url"), config.get("login")) if isinstance(config, dict) else (None, None)
    if not isinstance(url, str) or not isinstance(login, str) or not token:
        raise HubError(f"the credentials in {directory} are incomplete: {LOGIN_HINT}")
    return Credentials(url, login, token)


def remove_credentials() -> None:
    directory = hub_dir()
    for name in ("token", "config.json"):
        (directory / name).unlink(missing_ok=True)


# HTTP


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises HTTPError with the 3xx status, handled below


OPENER = urllib.request.build_opener(_NoRedirect)


def origin(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _send(method: str, url: str, headers: dict, data: bytes | None, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read()
    except urllib.error.URLError as exc:
        refused = isinstance(exc.reason, ConnectionRefusedError)
        raise Unreachable(f"cannot reach {origin(url)}: {exc.reason}", refused) from None
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        reason = f"no answer within {timeout:g}s" if isinstance(exc, TimeoutError) else str(exc) or type(exc).__name__
        raise Unreachable(f"cannot reach {origin(url)}: {reason}") from None


@functools.lru_cache(maxsize=32)
def _proxied(scheme: str, host: str) -> bool:
    """Whether urllib would send a request for ``host`` through a proxy (the environment's, or the system's)."""
    return scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(host)


def _dropped(sock) -> bool:
    """Whether an idle connection's socket has something to read: the other end closed it (or sent what nobody asked
    for), so it cannot carry another request."""
    try:
        if isinstance(sock, ssl.SSLSocket) and sock.pending():
            return True
        if hasattr(select, "poll"):
            poller = select.poll()
            poller.register(sock, select.POLLIN | select.POLLPRI)
            return bool(poller.poll(0))
        return bool(select.select([sock], [], [], 0)[0])
    except (OSError, ValueError):
        return True


class Connections:
    """Kept-alive connections to hubs, shared by the threads of a process: each request takes one to itself, and
    gives it back once the answer is read whole, unless either side asked to close it.

    A connection idle for over ``idle_timeout`` seconds, or that the hub closed meanwhile, is closed instead of
    reused, so a hub that restarted is reached on a new connection. A request whose sending fails on a reused
    connection is sent once more on a new one: the hub closed the connection before it could read the request whole.
    Once a request is sent, it is never sent again, whatever happens to its answer. Errors are those of ``_send``:
    ``Unreachable`` (``refused`` when connecting was refused) for a hub that gives no answer."""

    def __init__(self, idle_timeout: float = IDLE_TIMEOUT, max_idle: int = MAX_IDLE, clock=time.monotonic):
        self.idle_timeout = idle_timeout
        self.max_idle = max_idle
        self.clock = clock
        self.opened = 0  # connections opened so far
        self._lock = threading.Lock()
        self._idle: dict[tuple, list[tuple[float, http.client.HTTPConnection]]] = {}

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, {}
        for connections in idle.values():
            for _, conn in connections:
                conn.close()

    def _take(self, key: tuple) -> http.client.HTTPConnection | None:
        """The connection to ``key`` used last that can carry a request, or None."""
        while True:
            with self._lock:
                idle = self._idle.get(key)
                if not idle:
                    return None
                since, conn = idle.pop()
            if self.clock() - since <= self.idle_timeout and conn.sock is not None and not _dropped(conn.sock):
                return conn
            conn.close()

    def _give_back(self, key: tuple, conn: http.client.HTTPConnection) -> None:
        with self._lock:
            idle = self._idle.setdefault(key, [])
            if len(idle) < self.max_idle:
                idle.append((self.clock(), conn))
                return
        conn.close()

    def _open(self, scheme: str, host: str, port: int | None, timeout: float) -> http.client.HTTPConnection:
        kind = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = kind(host, port, timeout=timeout)
        conn.connect()
        with self._lock:
            self.opened += 1
        return conn

    def send(self, method: str, url: str, headers: dict, data: bytes | None, timeout: float) -> tuple[int, bytes]:
        """The status and body of ``method`` on ``url``, as ``_send`` answers them, on a kept-alive connection."""
        parts = urllib.parse.urlsplit(url)
        if _proxied(parts.scheme, parts.hostname or ""):
            return _send(method, url, headers, data, timeout)
        key = (parts.scheme, parts.hostname, parts.port)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn = self._take(key)
        reused = conn is not None
        while True:
            try:
                if conn is None:
                    conn = self._open(parts.scheme, parts.hostname, parts.port, timeout)
                else:
                    conn.sock.settimeout(timeout)
                conn.request(method, target, body=data, headers=headers)
                break
            except (OSError, http.client.HTTPException) as exc:
                if conn is not None:
                    conn.close()
                if reused:  # closed by the hub while it was idle: the request never reached it whole
                    conn, reused = None, False
                    continue
                refused = isinstance(exc, ConnectionRefusedError)
                raise Unreachable(f"cannot reach {origin(url)}: {exc}", refused) from None
        try:
            response = conn.getresponse()
            body = response.read()
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            conn.close()
            reason = (
                f"no answer within {timeout:g}s" if isinstance(exc, TimeoutError) else str(exc) or type(exc).__name__
            )
            raise Unreachable(f"cannot reach {origin(url)}: {reason}") from None
        if response.will_close:
            conn.close()
        else:
            self._give_back(key, conn)
        return response.status, body


CONNECTIONS = Connections()  # the process's kept-alive connections to hubs


def json_body(raw: bytes):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def put_presigned(url: str, path: Path, timeout: float = TIMEOUT) -> None:
    """PUT the file at ``path``, its exact bytes, to a presigned URL the hub handed out. The URL is a credential until
    it expires: an error names its host only."""
    size = path.stat().st_size
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(size),
        "User-Agent": f"evo-agents/{__version__}",
    }
    with open(path, "rb") as handle:
        status, _ = _send("PUT", url, headers, handle, timeout)
    if not 200 <= status < 300:
        raise HubError(f"the blob store at {origin(url)} answered HTTP {status} to an upload", status)


class _Slice:
    """``size`` bytes of an open file from ``offset``, read as a file: what http.client streams as a request body."""

    def __init__(self, handle, offset: int, size: int):
        handle.seek(offset)
        self._handle, self._left = handle, size

    def read(self, amount: int = -1) -> bytes:
        amount = self._left if amount is None or amount < 0 else min(amount, self._left)
        chunk = self._handle.read(amount) if amount else b""
        self._left -= len(chunk)
        return chunk


def put_presigned_part(url: str, path: Path, offset: int, size: int, timeout: float = TIMEOUT) -> None:
    """PUT ``size`` bytes of the file at ``path`` from ``offset``, a part of a multipart upload, to a presigned URL the
    hub handed out, streamed rather than held whole. The URL is a credential until it expires: an error names its host
    only."""
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(size),
        "User-Agent": f"evo-agents/{__version__}",
    }
    with open(path, "rb") as handle:
        status, _ = _send("PUT", url, headers, _Slice(handle, offset, size), timeout)
    if not 200 <= status < 300:
        raise HubError(f"the blob store at {origin(url)} answered HTTP {status} to an upload", status)


def get_presigned(url: str, path: Path, size: int, timeout: float = TIMEOUT) -> str:
    """GET a presigned URL the hub handed out into the file at ``path``, which must come to exactly ``size`` bytes;
    return the hex SHA-256 of what was written. A longer or shorter answer, or any status but 200, is a HubError and
    leaves no file. The URL is a credential until it expires: an error names its host only."""
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": f"evo-agents/{__version__}"})
    digest = hashlib.sha256()
    written = 0
    try:
        with OPENER.open(request, timeout=timeout) as response, open(path, "wb") as handle:
            while chunk := response.read(1024 * 1024):
                written += len(chunk)
                if written > size:
                    raise HubError(f"the blob store at {origin(url)} sent more than the {size} bytes asked for")
                digest.update(chunk)
                handle.write(chunk)
    except urllib.error.HTTPError as exc:
        exc.close()
        path.unlink(missing_ok=True)
        raise HubError(f"the blob store at {origin(url)} answered HTTP {exc.code} to a download", exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        path.unlink(missing_ok=True)
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else str(exc) or type(exc).__name__
        raise Unreachable(f"cannot reach {origin(url)}: {reason}") from None
    except HubError:
        path.unlink(missing_ok=True)
        raise
    if written != size:
        path.unlink(missing_ok=True)
        raise HubError(f"the blob store at {origin(url)} sent {written} of the {size} bytes asked for")
    return digest.hexdigest()


class Hub:
    """Calls to one hub, as the holder of ``token`` when one is given. ``headers`` go with every request besides the
    client's own, such as the worker protocol's header on the routes of a worker daemon."""

    def __init__(
        self, url: str, token: str | None = None, timeout: float = TIMEOUT, headers: Mapping[str, str] | None = None
    ):
        self.url = check_url(url)
        self.token = token
        self.timeout = timeout
        self.headers = dict(headers or {})

    def __repr__(self) -> str:
        return f"Hub({self.url!r})"

    def _headers(self) -> dict:
        headers = {**self.headers, "Accept": "application/json", "User-Agent": f"evo-agents/{__version__}"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def call(self, method: str, path: str, body: dict | None = None, *, timeout: float | None = None):
        """The decoded JSON answer, None for an empty one; HubError with the hub's message otherwise. ``timeout``
        replaces the hub's own for this request, for one whose work grows with its size, such as a blob commit."""
        headers = self._headers()
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        status, raw = _send(method, self.url + path, headers, data, self.timeout if timeout is None else timeout)
        return self._answer(status, raw)

    def upload(self, path: str, file: Path, media_type: str, *, timeout: float | None = None):
        """POST the bytes of ``file``, streamed, as ``media_type`` to ``path``; the decoded JSON answer, as ``call``."""
        headers = {**self._headers(), "Content-Type": media_type, "Content-Length": str(file.stat().st_size)}
        with open(file, "rb") as handle:
            status, raw = _send("POST", self.url + path, headers, handle, self.timeout if timeout is None else timeout)
        return self._answer(status, raw)

    def get_bytes(self, path: str, *, timeout: float | None = None) -> bytes:
        """GET ``path`` and the bytes it answers as they are, such as an image; a refusal raises as ``call``."""
        headers = {**self._headers(), "Accept": "*/*"}
        status, raw = _send("GET", self.url + path, headers, None, self.timeout if timeout is None else timeout)
        if status >= 300:
            self._answer(status, raw)
        return raw

    def _answer(self, status: int, raw: bytes):
        payload = json_body(raw)
        if 300 <= status < 400:
            raise HubError(f"the hub at {self.url} answered {status} with a redirect, which is not followed", status)
        if status >= 400:
            message = payload.get("message") if isinstance(payload, dict) else None
            code = payload.get("error") if isinstance(payload, dict) else None
            raise HubError(str(message or f"the hub at {self.url} answered HTTP {status}"), status, code, payload)
        return payload


# GitHub's device flow


def signed_in() -> tuple[Hub, Credentials]:
    """The hub this machine is signed in to, with the credentials it signs in with (``load_credentials``)."""
    credentials = load_credentials()
    return Hub(credentials.url, credentials.token), credentials


@dataclass(frozen=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


def github_url(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return check_url(env.get(GITHUB_URL_VARIABLE) or DEFAULT_GITHUB_URL, GITHUB_URL_VARIABLE)


def _github_post(base: str, path: str, form: dict) -> tuple[int, dict]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": f"evo-agents/{__version__}",
    }
    status, raw = _send("POST", base + path, headers, urllib.parse.urlencode(form).encode(), TIMEOUT)
    payload = json_body(raw)
    if status >= 500 or not isinstance(payload, dict):
        raise HubError(f"GitHub at {base} answered HTTP {status} to {path}; try again shortly", status)
    return status, payload


def _seconds(value, default: int) -> int:
    return value if type(value) is int and value >= 0 else default


def start_device_flow(base: str, client_id: str) -> DeviceCode:
    status, data = _github_post(base, "/login/device/code", {"client_id": client_id, "scope": DEVICE_SCOPE})
    fields = (data.get("device_code"), data.get("user_code"), data.get("verification_uri"))
    if status != 200 or not all(isinstance(value, str) and value for value in fields):
        error = data.get("error") or f"HTTP {status}"
        raise HubError(f"GitHub did not start the device flow ({error}): the hub's OAuth App must allow device flow")
    return DeviceCode(
        *fields,
        expires_in=_seconds(data.get("expires_in"), 900),
        interval=_seconds(data.get("interval"), DEFAULT_INTERVAL),
    )


def wait_for_token(
    base: str,
    client_id: str,
    device: DeviceCode,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Poll GitHub until the person has entered the code; the GitHub token, or HubError saying why not."""
    interval = device.interval
    deadline = clock() + device.expires_in
    failures = 0
    form = {"client_id": client_id, "device_code": device.device_code, "grant_type": DEVICE_GRANT}
    while True:
        if clock() + interval > deadline:
            raise HubError("the code expired before it was entered on GitHub: run `evo-agents hub login` again")
        sleep(interval)
        try:
            status, data = _github_post(base, "/login/oauth/access_token", form)
        except HubError:
            failures += 1
            if failures >= POLL_FAILURES:
                raise
            continue
        failures = 0
        token = data.get("access_token")
        if isinstance(token, str) and token:
            return token
        error = data.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval = max(interval + SLOW_DOWN_STEP, _seconds(data.get("interval"), 0))
            continue
        if error == "expired_token":
            raise HubError("the code expired before it was entered on GitHub: run `evo-agents hub login` again")
        if error == "access_denied":
            raise HubError("the sign-in was cancelled on GitHub")
        raise HubError(f"GitHub refused the device flow ({error or f'HTTP {status}'})", status, error)


def host_name() -> str:
    """This machine's name as token lists show it."""
    name = "".join(ch for ch in socket.gethostname() if ch.isprintable()).strip()
    return name[:255] or "unknown-host"


def login(
    url: str,
    *,
    out=None,
    env: Mapping[str, str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Sign in to the hub at ``url`` through GitHub's device flow and save the credentials; the hub's answer
    without the token. A previous token of this machine for the same hub is revoked once the new one is saved."""
    out = out or sys.stdout
    hub = Hub(url)
    base = github_url(env)
    config = hub.call("GET", paths.AUTH_CONFIG)
    client_id = config.get("github_client_id") if isinstance(config, dict) else None
    if not isinstance(client_id, str) or not client_id:
        raise HubError(f"the hub at {hub.url} did not give a GitHub client id")
    device = start_device_flow(base, client_id)
    print(f"First copy your one-time code: {device.user_code}", file=out)
    print(f"Then open {device.verification_uri} and enter it. Waiting for GitHub...", file=out, flush=True)
    github_token = wait_for_token(base, client_id, device, sleep=sleep, clock=clock)
    signed = hub.call("POST", paths.AUTH_GITHUB, {"github_token": github_token, "host": host_name()})
    if not isinstance(signed, dict) or not isinstance(signed.get("token"), str) or not signed.get("login"):
        raise HubError(f"the hub at {hub.url} did not answer the sign-in with a token")
    directory = login_target(hub.url)
    try:
        previous = credentials_in(directory)
    except HubError:
        previous = None
    save_credentials(hub.url, signed["login"], signed["token"], directory)
    if previous is not None and previous.url == hub.url and previous.token != signed["token"]:
        with contextlib.suppress(HubError):  # revoked or expired already, or the hub is busy: it expires unused
            Hub(hub.url, previous.token).call("POST", paths.AUTH_LOGOUT)
    return {key: value for key, value in signed.items() if key != "token"}
