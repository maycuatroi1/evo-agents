"""``evo-agents kg claude-entities``: the model command of the entities step, which runs Claude Code headless on this
machine's login, never an API key."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence

COMMAND = ("evo-agents", "kg", "claude-entities")
MODULE = "evo_agents.kg.claude_code"
BINARY_ENV = "EVO_KG_CLAUDE"
KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")  # never reach Claude Code: the login decides
LOGIN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
RUN_VARIABLE = "EVO_RUN_ID"
STOP_EXIT = 75  # EX_TEMPFAIL: the step stops at this item, a later build goes on
TIMEOUT_SECONDS = 280
ERROR_CHARS = 200
SYSTEM_PROMPT = "You extract entities and relations from a text and answer with one JSON object, nothing else."
LOGIN = re.compile(
    r"/login|not logged in|log ?in again|invalid api key|oauth token|authenticat|unauthori[sz]ed|\b401\b", re.I
)
LIMIT = re.compile(r"usage limit|limit reached|rate.?limit|too many requests|\b429\b|overloaded|\b529\b", re.I)
SECRET = re.compile(r"(sk-ant-[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]{16,}|Bearer\s+\S+)")


class ClaudeError(RuntimeError):
    pass


class ClaudeStop(ClaudeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def uses(command) -> bool:
    if not isinstance(command, (list, tuple)) or not command:
        return False
    argv = [str(a) for a in command]
    if os.path.basename(argv[0]) == "claude":
        return True
    for i in range(len(argv) - 1):
        if argv[i] == "kg" and argv[i + 1] == COMMAND[2]:
            return True
        if argv[i] == "-m" and argv[i + 1] == MODULE:
            return True
    return False


def binary(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    named = env.get(BINARY_ENV)
    if named:
        return named if os.path.isfile(named) and os.access(named, os.X_OK) else None
    return shutil.which("claude", path=env.get("PATH"))


def available(env: Mapping[str, str] | None = None) -> bool:
    return binary(env) is not None


def _masked(text: str) -> str:
    return SECRET.sub("[masked]", str(text))[:ERROR_CHARS]


LeaseEnv = Callable[[int, Mapping[str, str]], "Mapping[str, str] | None"]
_lease_env: LeaseEnv | None = None


def use_lease_env(lookup: LeaseEnv | None) -> None:
    global _lease_env
    _lease_env = lookup


def run_login(env: Mapping[str, str]) -> dict[str, str]:
    raw = str(env.get(RUN_VARIABLE) or "").strip()
    lookup = _lease_env
    if env.get(LOGIN_VARIABLE) or not raw.isdigit() or lookup is None:
        return {}
    try:
        leases = lookup(int(raw), env) or {}
    except (AttributeError, OSError):  # no AF_UNIX socket on this platform, or no worker home to read
        return {}
    value = leases.get(LOGIN_VARIABLE)
    return {LOGIN_VARIABLE: value} if isinstance(value, str) and value else {}


def with_run_login(env: Mapping[str, str]) -> dict[str, str]:
    return {**env, **run_login(env)}


def _environment(env: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in with_run_login(env).items() if k not in KEY_VARIABLES}


def argv(claude: str, model: str, system: str = SYSTEM_PROMPT) -> list[str]:
    return [
        claude,
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--max-turns",
        "1",
        "--system-prompt",
        system,
    ]


def _usage(result: Mapping) -> dict:
    used = result.get("usage") if isinstance(result.get("usage"), Mapping) else {}

    def number(key):
        value = used.get(key)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    usage = {
        "input_tokens": number("input_tokens")
        + number("cache_creation_input_tokens")
        + number("cache_read_input_tokens"),
        "output_tokens": number("output_tokens"),
    }
    cost = result.get("total_cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        usage["cost"] = float(cost)
    return usage


def _refusal(text: str) -> ClaudeStop | None:
    if LOGIN.search(text):
        return ClaudeStop("login", f"Claude Code has no usable login: {_masked(text)}")
    if LIMIT.search(text):
        return ClaudeStop("rate_limit", f"Claude Code reached a limit: {_masked(text)}")
    return None


def answer(
    request: Mapping,
    *,
    env: Mapping[str, str] | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict:
    from evo_agents.kg.entities import merge as entity_merge
    from evo_agents.kg.entities.mapping import EntitiesError, parse_answer, prompt

    env = os.environ if env is None else env
    model = request.get("model")
    if not isinstance(model, str) or not model:
        raise ClaudeError("the request names no model")
    text = request.get("text")
    if not isinstance(text, str):
        raise ClaudeError("the request has no text")
    kinds = [k for k in request.get("node_kinds") or [] if isinstance(k, str)]
    relations = [r for r in request.get("relations") or [] if isinstance(r, str)]
    claude = binary(env)
    if claude is None:
        raise ClaudeError("claude is not installed on this machine (install Claude Code and run claude login)")
    task = request.get("task")
    if task is not None and task not in entity_merge.TASKS:
        raise ClaudeError(f"the request asks for an unknown task {str(task)[:40]!r}")
    try:
        done = runner(
            argv(claude, model, entity_merge.SYSTEM if task else SYSTEM_PROMPT),
            input=text if task else prompt(text, kinds, relations, request.get("style") or "closed"),
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
            env=_environment(env),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ClaudeError(f"claude did not run: {type(exc).__name__}") from None
    try:
        result = json.loads(done.stdout or "")
    except ValueError:
        result = None
    if not isinstance(result, dict):
        said = f"{done.stderr or ''} {done.stdout or ''}"
        raise _refusal(said) or ClaudeError(f"claude exited {done.returncode} without a result: {_masked(said)}")
    said = str(result.get("result") or "")
    if result.get("is_error") or done.returncode != 0 or result.get("subtype") not in (None, "success"):
        why = f"{said} {result.get('subtype') or ''} {done.stderr or ''}"
        raise _refusal(why) or ClaudeError(f"claude failed: {_masked(why)}")
    try:
        data = parse_answer(said)
    except EntitiesError as exc:
        raise ClaudeError(str(exc)) from None
    if task:
        return {**{k: data[k] for k in entity_merge.ANSWER_KEYS if k in data}, "usage": _usage(result)}
    return {"nodes": data.get("nodes") or [], "edges": data.get("edges") or [], "usage": _usage(result)}


def main(argv_: Sequence[str] | None = None, *, stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        request = json.loads(stdin.read())
        if not isinstance(request, dict):
            raise ValueError("not an object")
    except ValueError as exc:
        print(json.dumps({"error": f"the request is not a JSON object: {exc}"}), file=stdout)
        return 1
    try:
        got = answer(request)
    except ClaudeStop as stop:
        print(json.dumps({"stop": stop.kind, "error": str(stop)}), file=stdout)
        return STOP_EXIT
    except ClaudeError as exc:
        print(json.dumps({"error": _masked(str(exc))}), file=stdout)
        return 1
    print(json.dumps(got, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
