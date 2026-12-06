"""What a run checks once it holds its leases, before it fetches or starts its agent (docs/workers.md)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from evo_agents import __version__
from evo_agents.hub.credentials.core import normalize_origin
from evo_agents.hub.curator.judge import programs
from evo_agents.hub.verify_words import command_name, shell_problem
from evo_agents.worker import gitops

PROBE_TIMEOUT_SECONDS = 60.0
GITHUB_API_URL = "https://api.github.com"
GITHUB_TIMEOUT_SECONDS = 20.0
GH_TIMEOUT_SECONDS = 10.0
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN")
INSTALLATION_TOKEN = "ghs_"
PULL_PERMISSION = "pull_requests: write"
PROBE_BRANCH = "refs/heads/evo-run/preflight-{id}"
REFUSED = re.compile(
    rf"{gitops.AUTH_FAILURE.pattern}|terminal prompts disabled|Permission denied \(publickey|Permission to \S+ denied"
    r"|marked as read only|Repository not found|repository '[^']*' not found|returned error: 403|HTTP 403",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Problem:
    cause: str
    message: str


def is_local(url: str) -> bool:
    return not normalize_origin(url).startswith("https://")


def refused(text: str) -> bool:
    return bool(REFUSED.search(text or ""))


async def can_reach(checkout: Path, run_id: int, *, push: bool, env: Mapping[str, str]) -> tuple[str, str] | None:
    questions = [("read", ("ls-remote", "--quiet", "origin", "HEAD"))]
    if push:
        target = PROBE_BRANCH.format(id=run_id)
        questions.append(("push", ("push", "--dry-run", "--no-verify", "--quiet", "origin", f"HEAD:{target}")))
    for what, question in questions:
        try:
            code, out, err = await gitops.RunGit(checkout).arun(
                *question, env=env, check=False, timeout=PROBE_TIMEOUT_SECONDS
            )
        except gitops.GitError:
            return None
        said = err or out
        if code != 0 and refused(said):
            return what, _tail(said)
    return None


class Unclear(Exception):
    pass


async def gh_token(env: Mapping[str, str], *, login: bool = True) -> tuple[str | None, str]:
    for name in TOKEN_VARIABLES:
        value = (env.get(name) or "").strip()
        if value:
            return value, name
    unset = "neither GH_TOKEN nor GITHUB_TOKEN is set"
    if not login:
        return None, f"{unset}, and the agent's gh sees no login of this machine (its config dir is its own)"
    gh = shutil.which("gh", path=env.get("PATH") or os.defpath)
    if gh is None:
        return None, f"{unset}, and gh is not on the run's PATH"
    try:
        process = await asyncio.create_subprocess_exec(
            gh,
            "auth",
            "token",
            "--hostname",
            "github.com",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**env, "GH_PROMPT_DISABLED": "1"},
        )
    except OSError as exc:
        raise Unclear(f"gh did not start: {exc}") from None
    try:
        out, _ = await asyncio.wait_for(process.communicate(), GH_TIMEOUT_SECONDS)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise Unclear(f"`gh auth token` did not answer within {GH_TIMEOUT_SECONDS:g}s") from None
    value = out.decode("utf-8", errors="replace").strip()
    if process.returncode == 0 and value:
        return value, "gh"
    return None, f"{unset}, and gh on this worker is not signed in to github.com"


async def pull_refusal(owner: str, repo: str, token: str) -> str | None:
    where = f"{owner}/{repo}"
    if token.startswith(INSTALLATION_TOKEN):
        status, headers, body = await github_call("POST", f"/repos/{owner}/{repo}/pulls", token, {})
        if status == 422:
            return None
        if status == 403 and not _rate_limited(headers, body):
            needed = headers.get("x-accepted-github-permissions") or "pull_requests=write"
            return f"lacks {PULL_PERMISSION} on {where} (GitHub answered 403: {_said(body)}; it accepts {needed})"
        return _refusal(status, headers, body, where)
    status, headers, body = await github_call("GET", f"/repos/{owner}/{repo}", token)
    if status != 200:
        return _refusal(status, headers, body, where)
    if not isinstance(body, dict):
        raise Unclear(f"GitHub's answer for {where} is not a repository")
    scopes = headers.get("x-oauth-scopes")
    if scopes is not None:  # a classic or OAuth token; a fine-grained one has no scopes
        held = {scope.strip() for scope in scopes.split(",") if scope.strip()}
        needed = "repo" if body.get("private") is not False else "public_repo"
        if "repo" not in held and needed not in held:
            return f"lacks the scope {needed} (it has {', '.join(sorted(held)) or 'none'})"
    permissions = body.get("permissions")
    if not isinstance(permissions, dict):
        raise Unclear(f"GitHub did not say what the token's user may do in {where}")
    if permissions.get("push") is not True:
        return f"belongs to a user who may not push to {where} (GitHub's permissions.push is false)"
    return None


def _refusal(status: int, headers: Mapping[str, str], body, where: str) -> str:
    if status == 401:
        return f"is not valid (GitHub answered 401: {_said(body)})"
    if status == 404:
        return f"does not see {where} (GitHub answered 404: {_said(body)})"
    if status == 403 and not _rate_limited(headers, body):
        return f"is refused {where} (GitHub answered 403: {_said(body)})"
    raise Unclear(f"GitHub answered {status} for {where}: {_said(body)}")


def _rate_limited(headers: Mapping[str, str], body) -> bool:
    return headers.get("x-ratelimit-remaining") == "0" or "rate limit" in _said(body).lower()


def _said(body) -> str:
    message = body.get("message") if isinstance(body, dict) else None
    return _tail(message, 200) if isinstance(message, str) and message.strip() else "no message"


async def github_call(
    method: str, path: str, token: str, body: dict | None = None
) -> tuple[int, dict[str, str], object]:
    return await asyncio.to_thread(_github_call, method, path, token, body)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # the Authorization header must not follow a redirect to another host


_OPENER = urllib.request.build_opener(_NoRedirect)


def _github_call(method: str, path: str, token: str, body: dict | None) -> tuple[int, dict[str, str], object]:
    request = urllib.request.Request(
        f"{GITHUB_API_URL}{path}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"evo-agents/{__version__}",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    try:
        with _OPENER.open(request, timeout=GITHUB_TIMEOUT_SECONDS) as response:
            status, headers, raw = response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        status, headers = exc.code, exc.headers
        try:
            raw = exc.read()
        except OSError:
            raw = b""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or type(exc).__name__
        raise Unclear(f"GitHub did not answer: {reason}") from None
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = None
    return status, {name.lower(): value for name, value in (headers or {}).items()}, payload


def missing_programs(commands: Iterable[str], path: str | None) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    search = path if path is not None else os.defpath
    for command in commands:
        for program in programs(command):
            if program in seen:
                continue
            seen.add(program)
            if program.startswith("/"):
                present = os.path.isfile(program) and os.access(program, os.X_OK)
            else:
                present = shutil.which(program, path=search) is not None
            if not present:
                found.append((program, command))
    return found


def verify_problems(
    commands: Iterable[str | tuple[str | None, str]], path: str | None, *, what: str = "verify command"
) -> list[Problem]:
    found: list[Problem] = []
    seen: set[str] = set()
    for item in commands:
        key, command = item if isinstance(item, tuple) else (None, item)
        where = f"step {key}: " if key not in (None, "") else ""
        said = f"{where}{what} `{_cut(command, 200)}`"
        missing = [program for program, _ in missing_programs([command], path)]
        unrunnable = shell_problem(command)
        if unrunnable is not None:
            message = f"{said} is not runnable as a shell command: it {unrunnable}"
            absent = [program for program in missing if command_name(program)]
            if absent:
                named = ", ".join(f"`{program}`" for program in absent)
                message += f"; it also runs {named}, which this worker does not have"
            found.append(Problem("missing_tool", f"{message}: rewrite the verify as a command"))
            continue
        for program in missing:
            if program not in seen:
                seen.add(program)
                found.append(Problem("missing_tool", f"{said} calls {program}, which is not on this worker's PATH"))
    return found


def hidden_problems(checks: list[str], path: str | None) -> list[Problem]:
    return [
        Problem(
            "missing_tool",
            f"hidden check {index} of {len(checks)} calls a program that is not on this worker's PATH",
        )
        for index, check in enumerate(checks, start=1)
        if missing_programs([check], path)
    ]


def summary(problems: list[Problem]) -> str:
    said = "; ".join(problem.message for problem in problems)
    return f"preflight: {said}; the agent did not start"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _tail(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else "..." + text[-limit:]
