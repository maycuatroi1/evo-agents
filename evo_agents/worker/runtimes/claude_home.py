"""A Claude Code config dir of its own for a run's agent, with its login (docs/workers.md)."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

from evo_agents.hub.runs import core as runs
from evo_agents.infra import lock as file_lock

RUNTIME = "claude-code"
CONFIG_DIR = f"{runs.RESULT_DIR}/claude-config"
CREDENTIALS_FILE = ".credentials.json"
GLOBAL_FILE = ".claude.json"
KEYCHAIN_ITEM = "Claude Code-credentials"
KEYCHAIN_TIMEOUT = 10.0
SERVER = "evo-hub"
OAUTH_TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
GH_DIR = f"{runs.RESULT_DIR}/gh-config"
STRICT_MCP = "--strict-mcp-config"
OAUTH_KEY = "claudeAiOauth"
OWNER_SETUP = ("CLAUDE.md", "settings.json", "skills", "agents", "commands", "plugins", "output-styles", "rules")
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
SCOPES = (
    "user:profile",
    "user:inference",
    "user:sessions:claude_code",
    "user:mcp_servers",
    "user:file_upload",
    "user:plugins",
)
REFRESH_BEFORE_SECONDS = 3600.0
REFRESH_TIMEOUT = 30.0
REFRESH_LOCK = "claude-refresh.lock"
REFUSAL = (
    "a run under an agent profile that is not its project's default runs Claude Code with a config dir of its own "
    f"and needs a login: the hub leased it no {OAUTH_TOKEN}, because no account of the owner for it was free (each is "
    "busy, cooling down, paused or limited, or none is set up: the run's events say which), and this machine has no "
    f"login to fall back on (no {CREDENTIALS_FILE} in the owner's Claude Code config dir, no keychain item "
    f"{KEYCHAIN_ITEM}). Free or add an account for {OAUTH_TOKEN} (made by `claude setup-token`), or sign Claude Code "
    "in on the worker"
)
POOL_REFUSAL = (
    "this agent runs in pool mode, whose run takes its model account from the agent's account pool alone, and the "
    f"hub leased the run none ({OAUTH_TOKEN}); the machine's own login is never used for it: an admin must add a "
    "usable account to the agent's account pool"
)
GATEWAY_LOGIN = "the run's token to the hub's gateway route (ANTHROPIC_AUTH_TOKEN), and no Claude login"
OWNER_HOME_NOTE = (
    "{runtime} runs with this machine's home and its configuration there: only a claude-code agent under a profile "
    "that is not its project's default gets a config dir of its own."
)


class RefreshFailed(RuntimeError):
    pass


def wanted(spec: Mapping, runtime: str, gateway: bool = False) -> bool:
    return (
        (bool(spec.get("own_home")) or bool(spec.get("account_pool")) or gateway)
        and runtime == RUNTIME
        and not spec.get("environment")
    )


def pooled(spec: Mapping) -> bool:
    return bool(spec.get("account_pool"))


def keeps_owner_setup(spec: Mapping, runtime: str) -> bool:
    return pooled(spec) and bool(spec.get("owner_setup")) and wanted(spec, runtime)


def keeps_owner_home(spec: Mapping, runtime: str) -> bool:
    return bool(spec.get("own_home")) and runtime != RUNTIME and not spec.get("environment")


def config_dir(worktree: Path | str) -> Path:
    return Path(worktree) / CONFIG_DIR


def gh_dir(worktree: Path | str) -> Path:
    return Path(worktree) / GH_DIR


def isolated(run: Mapping, runtime: str, env: Mapping[str, str], worktree: Path | str) -> bool:
    configured = env.get("CLAUDE_CONFIG_DIR") or ""
    return wanted(run, runtime, True) and bool(configured) and Path(configured) == config_dir(worktree)


def mcp_config(servers: Mapping[str, dict]) -> list[str]:
    given = ["--mcp-config", json.dumps({"mcpServers": dict(servers)})] if servers else []
    return [*given, STRICT_MCP]


def owner_dir(env: Mapping[str, str]) -> Path:
    configured = env.get("CLAUDE_CONFIG_DIR") or ""
    if os.path.isabs(configured):
        return Path(configured)
    return Path(env.get("HOME") or os.path.expanduser("~")) / ".claude"


def keychain_secret() -> str | None:
    if platform.system() != "Darwin":
        return None
    user = os.environ.get("USER") or ""
    command = ["security", "find-generic-password", *(["-a", user] if user else []), "-w", "-s", KEYCHAIN_ITEM]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=KEYCHAIN_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    secret = done.stdout.strip()
    return secret if done.returncode == 0 and secret else None


def owner_login(env: Mapping[str, str], keychain: Callable[[], str | None] | None = None) -> tuple[str, str] | None:
    path = owner_dir(env) / CREDENTIALS_FILE
    try:
        return path.read_text(encoding="utf-8"), str(path)
    except (OSError, UnicodeDecodeError):
        pass
    secret = (keychain or keychain_secret)()
    return (secret, f"the keychain item {KEYCHAIN_ITEM}") if secret else None


def without_refresh(credentials: str) -> str:
    try:
        data = json.loads(credentials)
    except ValueError:
        return credentials
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if isinstance(oauth, dict) and "refreshToken" in oauth:
        del oauth["refreshToken"]
        return json.dumps(data)
    return credentials


def _expires_at(credentials: str) -> float | None:
    try:
        oauth = json.loads(credentials).get(OAUTH_KEY)
    except (ValueError, AttributeError):
        return None
    value = oauth.get("expiresAt") if isinstance(oauth, dict) else None
    return value / 1000.0 if isinstance(value, int | float) and not isinstance(value, bool) else None


def expiring(credentials: str, now: float | None = None) -> bool:
    expires = _expires_at(credentials)
    return expires is not None and expires - (time.time() if now is None else now) < REFRESH_BEFORE_SECONDS


def post_token(body: dict) -> dict:
    request = urllib.request.Request(
        TOKEN_URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "evo-agents"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=REFRESH_TIMEOUT) as answer:  # noqa: S310 (a fixed https URL)
            return json.loads(answer.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            code = json.loads(exc.read().decode()).get("error")
        except (ValueError, AttributeError, OSError):
            code = None
        said = f" ({code})" if isinstance(code, str) and code.isprintable() and len(code) < 80 else ""
        raise RefreshFailed(f"{TOKEN_URL} answered HTTP {exc.code}{said}") from None
    except (OSError, ValueError) as exc:
        raise RefreshFailed(f"{TOKEN_URL} did not answer: {type(exc).__name__}") from None


def _refreshed(credentials: str, answer: Mapping, now: float) -> str:
    data = json.loads(credentials)
    oauth = data[OAUTH_KEY]
    token, lifetime = answer.get("access_token"), answer.get("expires_in")
    if not isinstance(token, str) or not token or not isinstance(lifetime, int | float):
        raise RefreshFailed(f"{TOKEN_URL} answered without an access token and its lifetime")
    oauth["accessToken"] = token
    oauth["expiresAt"] = int((now + float(lifetime)) * 1000)
    if isinstance(answer.get("refresh_token"), str) and answer["refresh_token"]:
        oauth["refreshToken"] = answer["refresh_token"]
    if isinstance(answer.get("refresh_token_expires_in"), int | float):
        oauth["refreshTokenExpiresAt"] = int((now + float(answer["refresh_token_expires_in"])) * 1000)
    if isinstance(answer.get("scope"), str) and answer["scope"].strip():
        oauth["scopes"] = answer["scope"].split()
    return json.dumps(data)


def _write_keeping_mode(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777
    part = path.with_name(path.name + ".evo-part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class _Lock:
    def __init__(self, path: Path | None):
        self.path, self.fd = path, None

    def __enter__(self):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            file_lock.lock(self.fd)
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)  # closing the file releases its lock
            self.fd = None


def refresh_owner(
    env: Mapping[str, str], lock: Path | None, post: Callable[[dict], dict] | None = None, now: float | None = None
) -> bool:
    path = owner_dir(env) / CREDENTIALS_FILE
    with _Lock(lock):
        try:
            credentials = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        if not expiring(credentials, now):
            return False
        try:
            oauth = json.loads(credentials)[OAUTH_KEY]
            refresh = oauth.get("refreshToken")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RefreshFailed(f"{path} holds no {OAUTH_KEY} login to refresh") from None
        if not isinstance(refresh, str) or not refresh:
            raise RefreshFailed(f"the login in {path} has no refresh token")
        scopes = oauth.get("scopes")
        scopes = scopes if isinstance(scopes, list) and scopes and all(isinstance(x, str) for x in scopes) else SCOPES
        body = {
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": CLIENT_ID,
            "scope": " ".join(scopes),
        }
        try:
            answer = (post_token if post is None else post)(body)
            fresh = _refreshed(credentials, answer, time.time() if now is None else now)
        except RefreshFailed:
            try:  # the owner's Claude Code may have refreshed it meanwhile, spending the same refresh token
                if not expiring(path.read_text(encoding="utf-8"), now):
                    return False
            except (OSError, UnicodeDecodeError):
                pass
            raise
        _write_keeping_mode(path, fresh)
        return True


def _write_private(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(text)
    os.replace(part, path)


def link_owner_setup(directory: Path, owner_env: Mapping[str, str], keep: bool = True) -> list[str]:
    owner = owner_dir(owner_env)
    if owner.resolve() == directory.resolve():
        return []
    linked = []
    for name in OWNER_SETUP:
        link, target = directory / name, owner / name
        if link.is_symlink():
            link.unlink()
        if not keep or not target.exists():
            continue
        if link.is_dir():
            shutil.rmtree(link)
        elif link.exists():
            link.unlink()
        link.symlink_to(target)
        linked.append(name)
    return linked


def _global_config(directory: Path, server: dict | None) -> str:
    try:
        data = json.loads((directory / GLOBAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["hasCompletedOnboarding"] = True
    servers = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else {}
    servers.pop(SERVER, None)
    if server is not None:
        servers[SERVER] = server
    data["mcpServers"] = servers
    return json.dumps(data, indent=2)


def prepare(
    directory: Path,
    *,
    owner_env: Mapping[str, str],
    leased: bool,
    server: dict | None,
    gateway: bool = False,
    keychain: Callable[[], str | None] | None = None,
    lock: Path | None = None,
    post: Callable[[dict], dict] | None = None,
    pooled: bool = False,
    owner_setup: bool = False,
) -> str | None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    (directory / ".gitignore").write_text("*\n", encoding="utf-8")
    _write_private(directory / GLOBAL_FILE, _global_config(directory, server))
    link_owner_setup(directory, owner_env, keep=owner_setup)
    (directory.parent / Path(GH_DIR).name).mkdir(mode=0o700, exist_ok=True)
    copy = directory / CREDENTIALS_FILE
    if gateway:
        copy.unlink(missing_ok=True)
        return GATEWAY_LOGIN
    if leased:
        copy.unlink(missing_ok=True)
        return f"the lease's {OAUTH_TOKEN}"
    if pooled:
        copy.unlink(missing_ok=True)
        return None
    own = owner_dir(owner_env).resolve() == directory.resolve()
    refreshed = False if own else refresh_owner(owner_env, lock, post)
    found = None if own else owner_login(owner_env, keychain)
    if found is None:
        copy.unlink(missing_ok=True)
        return None
    credentials, source = found
    _write_private(copy, without_refresh(credentials))
    return f"a copy of {source}" + (", refreshed first: its access token expired within the hour" if refreshed else "")


def carry_session(directory: Path, owner_env: Mapping[str, str], session_id: str) -> Path | None:
    name = f"{session_id}.jsonl"
    mine = directory / "projects"
    if mine.is_dir():
        for found in mine.glob(f"*/{name}"):
            return found
    owner = owner_dir(owner_env) / "projects"
    if not owner.is_dir() or owner.resolve() == mine.resolve():
        return None
    for found in owner.glob(f"*/{name}"):
        target = mine / found.parent.name
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2(found, target / name)
        sub = found.parent / session_id
        if sub.is_dir():
            shutil.copytree(sub, target / session_id, dirs_exist_ok=True)
        return target / name
    return None


def note(directory: Path, login: str, owner_setup: bool = False) -> str:
    if owner_setup:
        return (
            f"Claude Code runs with a config dir of its own, {directory}, as the agent's account pool asks: it links "
            f"the owner's CLAUDE.md, settings, skills, agents, commands and plugins, never the owner's login. Its login "
            f"is {login}."
        )
    why = "through the hub's gateway route" if login == GATEWAY_LOGIN else "under a profile not the project's default"
    return (
        f"Claude Code runs with a config dir of its own, {directory}, {why}: none of the owner's user settings, "
        f"hooks, plugins, skills, agents, CLAUDE.md or memory load. Its login is {login}."
    )
