"""How the daemon starts Chromium for a run, with the same flags every time (see docs/browser.md)."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from evo_agents.infra.files import JsonFile
from evo_agents.infra.process import ProcessGroup
from evo_agents.worker import platform as platforms

PORT_FILE = "DevToolsActivePort"
PREFERENCES = "Default/Preferences"
WINDOW = "1280,943"
DIR_MODE = 0o700
PLATFORMS = {"darwin": "Macintosh; Intel Mac OS X 10_15_7", "linux": "X11; Linux x86_64"}
USER_AGENT = "Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
TERM_GRACE_SECONDS = 5.0
FONTS_CONF = "fonts.conf"


def user_agent(version: str) -> str:
    return USER_AGENT.format(platform=PLATFORMS[platforms.of().browser_system], major=version.split(".")[0])


def flags(profile: Path, version: str, *, sandbox: bool, port: int = 0, headed: bool = False) -> list[str]:
    found = [
        *([] if headed else ["--headless=new"]),
        f"--user-data-dir={profile}",
        f"--remote-debugging-port={port}",
        "--password-store=basic",
        "--use-mock-keychain",
        "--no-first-run",
        "--no-default-browser-check",
        f"--window-size={WINDOW}",
        "--disable-blink-features=AutomationControlled",
        f"--user-agent={user_agent(version)}",
    ]
    if not sandbox:
        found.append("--no-sandbox")
    return [*found, "about:blank"]


def environment(base: Mapping[str, str], libraries: str | None) -> dict[str, str]:
    env = dict(base)
    if libraries:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(item for item in (libraries, env.get("LD_LIBRARY_PATH")) if item)
        parents = Path(libraries).parents
        fonts = parents[2] / FONTS_CONF if len(parents) > 2 else None
        if fonts is not None and "FONTCONFIG_FILE" not in env and fonts.is_file():
            env["FONTCONFIG_FILE"] = str(fonts)
    return env


def quiet_passwords(profile: Path) -> None:
    path = profile / PREFERENCES
    path.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    held = JsonFile(path).read_object()
    held["credentials_enable_service"] = False
    section = held.get("profile") if isinstance(held.get("profile"), dict) else {}
    held["profile"] = {**section, "password_manager_enabled": False}
    path.write_text(json.dumps(held), encoding="utf-8")


def start(
    executable: Path | str,
    profile: Path,
    version: str,
    *,
    sandbox: bool,
    libraries: str | None,
    base_env: Mapping[str, str],
    log_path: Path,
    port: int = 0,
    headed: bool = False,
) -> subprocess.Popen:
    profile.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    os.chmod(profile, DIR_MODE)
    quiet_passwords(profile)
    (profile / PORT_FILE).unlink(missing_ok=True)
    with open(log_path, "ab") as log:
        return subprocess.Popen(
            [str(executable), *flags(profile, version, sandbox=sandbox, port=port, headed=headed)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=environment(base_env, libraries),
            start_new_session=True,
        )


def port(profile: Path) -> tuple[int, str] | None:
    try:
        lines = (profile / PORT_FILE).read_text(encoding="utf-8").split()
    except OSError:
        return None
    if len(lines) < 2 or not lines[0].isdigit() or not lines[1].startswith("/devtools/browser/"):
        return None
    return int(lines[0]), lines[1]


def kill(process: subprocess.Popen, grace: float = TERM_GRACE_SECONDS) -> None:
    if not ProcessGroup(process.pid).stop(grace, lambda seconds: _reaped(process, seconds)):
        _reaped(process, grace)


def _reaped(process: subprocess.Popen, seconds: float) -> bool:
    try:
        process.wait(seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


def tail_text(text: str, limit: int = 600) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else "..." + text[-limit:]


def tail(path: Path, limit: int = 600) -> str:
    try:
        return tail_text(path.read_text(encoding="utf-8", errors="replace"), limit)
    except OSError:
        return ""
