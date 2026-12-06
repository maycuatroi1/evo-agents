"""The hub client behind ``evo-agents hub login``, ``logout``, ``whoami``, ``token`` and ``admin``.

Standard library only, but for PyYAML when there is a harness.yaml to read."""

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
TIMEOUT = 30.0
DEVICE_SCOPE = "read:user"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_INTERVAL_SECONDS = 5
SLOW_DOWN_STEP_SECONDS = 5
POLL_FAILURES = 3
# evo-cli reads exit 2 with argparse's "invalid choice" as an evo-agents too old for the command it ran.
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_UNAVAILABLE = 69
EXIT_TEMPFAIL = 75
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
IDLE_TIMEOUT_SECONDS = 30.0
MAX_IDLE = 8
DIR_MODE = 0o700
FILE_MODE = 0o600
LOGIN_HINT = "run `evo-agents hub login --url URL`"
HOME_VARIABLE = "EVO_HUB_HOME"
TOKEN_VARIABLE = HUB_TOKEN_ENV
URL_VARIABLE = HUB_URL_ENV
TRANSIENT = frozenset({408, 429, 502, 503, 504})


class HubError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None, payload=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.payload = payload

    @property
    def from_hub(self) -> bool:
        return (
            isinstance(self.code, str)
            and isinstance(self.payload, dict)
            and isinstance(self.payload.get("message"), str)
        )


class NotSignedIn(HubError):
    pass


class Unreachable(HubError):
    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


def exit_status(exc: HubError) -> int:
    if isinstance(exc, Unreachable):
        return EXIT_UNAVAILABLE
    if exc.status is not None and (exc.status >= 500 or exc.status == 429):
        return EXIT_TEMPFAIL
    return EXIT_FAILED


def transient(exc: HubError) -> bool:
    return isinstance(exc, Unreachable) or exc.status in TRANSIENT or (exc.status == 404 and not exc.from_hub)


@dataclass(frozen=True)
class Credentials:
    url: str
    login: str
    token: str
    run: int | None = None
    from_env: bool = False
    source: str = field(default="", compare=False)

    def __repr__(self) -> str:  # the token stays out of tracebacks
        run = "" if self.run is None else f", run={self.run}"
        source = f", from {TOKEN_VARIABLE}" if self.from_env else ""
        return f"Credentials(url={self.url!r}, login={self.login!r}{run}{source})"


def hub_dir() -> Path:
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


_start: Path | None = None


def look_from(directory: Path | str | None) -> None:
    global _start
    _start = Path(directory) if directory else None


def _harness_start() -> Path:
    if _start is not None:
        return _start
    project = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(project) if project and os.path.isabs(project) else Path.cwd()


def harness_hub_url(start: Path | None = None) -> tuple[str, Path] | None:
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
    from evo_agents.harness import load_yaml

    try:
        data = load_yaml(manifest)
    except Exception:  # noqa: BLE001 - an unreadable harness.yaml leaves the sign-in as it was before hub.url
        return None
    hub = data.get("hub") if isinstance(data, dict) else None
    url = hub.get("url") if isinstance(hub, dict) else None
    return url if isinstance(url, str) and url.strip() else None


def _saved_url(directory: Path) -> str | None:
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
    return _home_variable() or login_dir(url)


def check_url(url: str, what: str = "the hub URL") -> str:
    url = (url or "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise HubError(f"{what} must look like https://hub.example.org, not {url!r}")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK:
        raise HubError(f"{what} must use https: a token sent to {parts.hostname} over http can be read on the way")
    return url


def _private_dir(directory: Path | None = None) -> Path:
    directory = directory or hub_dir()
    directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    os.chmod(directory, DIR_MODE)  # mkdir's mode goes through the umask, and an older directory may be wider
    return directory


def save_credentials(url: str, login: str, token: str, directory: Path | None = None) -> Path:
    directory = _private_dir(directory)
    saved = {"url": url, "login": login, "token": token}
    write_private(directory / "config.json", json.dumps(saved, indent=2).encode() + b"\n")
    write_private(directory / "token", token.encode() + b"\n")
    return directory


def env_credentials(environ: Mapping[str, str] | None = None) -> Credentials | None:
    environ = os.environ if environ is None else environ
    token, url = environ.get(TOKEN_VARIABLE, "").strip(), environ.get(URL_VARIABLE, "").strip()
    if not token or not url:
        return None
    return Credentials(check_url(url, URL_VARIABLE), "", token, from_env=True)


def load_credentials() -> Credentials:
    found = env_credentials()
    if found is not None:
        return replace(found, source=f"{TOKEN_VARIABLE} and {URL_VARIABLE}")
    return saved_credentials()


def saved_credentials() -> Credentials:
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
    return scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(host)


def _dropped(sock) -> bool:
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
    def __init__(self, idle_timeout: float = IDLE_TIMEOUT_SECONDS, max_idle: int = MAX_IDLE, clock=time.monotonic):
        self.idle_timeout = idle_timeout
        self.max_idle = max_idle
        self.clock = clock
        self.opened = 0
        self._lock = threading.Lock()
        self._idle: dict[tuple, list[tuple[float, http.client.HTTPConnection]]] = {}

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, {}
        for connections in idle.values():
            for _, conn in connections:
                conn.close()

    def _take(self, key: tuple) -> http.client.HTTPConnection | None:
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


CONNECTIONS = Connections()


def json_body(raw: bytes):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def put_presigned(url: str, path: Path, timeout: float = TIMEOUT) -> None:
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
    def __init__(self, handle, offset: int, size: int):
        handle.seek(offset)
        self._handle, self._left = handle, size

    def read(self, amount: int = -1) -> bytes:
        amount = self._left if amount is None or amount < 0 else min(amount, self._left)
        chunk = self._handle.read(amount) if amount else b""
        self._left -= len(chunk)
        return chunk


def put_presigned_part(url: str, path: Path, offset: int, size: int, timeout: float = TIMEOUT) -> None:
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
        headers = self._headers()
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        status, raw = _send(method, self.url + path, headers, data, self.timeout if timeout is None else timeout)
        return self._answer(status, raw)

    def upload(self, path: str, file: Path, media_type: str, *, timeout: float | None = None):
        headers = {**self._headers(), "Content-Type": media_type, "Content-Length": str(file.stat().st_size)}
        with open(file, "rb") as handle:
            status, raw = _send("POST", self.url + path, headers, handle, self.timeout if timeout is None else timeout)
        return self._answer(status, raw)

    def get_bytes(self, path: str, *, timeout: float | None = None) -> bytes:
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


def signed_in() -> tuple[Hub, Credentials]:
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
        interval=_seconds(data.get("interval"), DEFAULT_INTERVAL_SECONDS),
    )


def wait_for_token(
    base: str,
    client_id: str,
    device: DeviceCode,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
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
            interval = max(interval + SLOW_DOWN_STEP_SECONDS, _seconds(data.get("interval"), 0))
            continue
        if error == "expired_token":
            raise HubError("the code expired before it was entered on GitHub: run `evo-agents hub login` again")
        if error == "access_denied":
            raise HubError("the sign-in was cancelled on GitHub")
        raise HubError(f"GitHub refused the device flow ({error or f'HTTP {status}'})", status, error)


def host_name() -> str:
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
