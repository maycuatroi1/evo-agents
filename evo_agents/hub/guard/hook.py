"""The guard of private names in a member's Claude Code session (core plugin guard, docs/guard.md): the policy
taken at SessionStart and the PreToolUse check of what a Bash command commits, pushes or writes with gh."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from evo_agents import guard_check
from evo_agents.hub.api import paths
from evo_agents.hub.client import Hub, HubError, hub_dir
from evo_agents.infra.files import JsonFile
from evo_agents.private_names import Policy

POLICY_FILE = "guard-policy.json"
COMMIT = re.compile(r"(?:^|[\s;&|(])git(?:\s+-C\s+\S+|\s+-c\s+\S+)*\s+commit\b")
PUSH = re.compile(r"(?:^|[\s;&|(])git(?:\s+-C\s+\S+|\s+-c\s+\S+)*\s+push\b(?P<rest>[^;&|\n]*)")
GH = re.compile(r"(?:^|[\s;&|(])gh\s+(?:pr|issue|release|api)\b")
CD = re.compile(r"(?:^|[;&|(]\s*)cd\s+(?P<dir>\"[^\"]+\"|'[^']+'|[^\s;&|]+)")
GIT_DIR = re.compile(r"\bgit\s+-C\s+(?P<dir>\"[^\"]+\"|'[^']+'|\S+)")
REPO_FLAG = re.compile(r"(?:--repo[= ]|-R\s*)(?P<repo>[\w.-]+/[\w.-]+|\S+://\S+)")
FILE_FLAG = re.compile(r"(?:--body-file|--notes-file|--file|-F)[= ](?P<file>\"[^\"]+\"|'[^']+'|[^\s;&|]+)")
REDIRECT = re.compile(r"\s\d*[<>]")
PUSH_VALUED = {"-o", "--push-option", "--receive-pack", "--exec"}
DELETE_FLAGS = {"-d", "--delete"}


def policy_path() -> Path:
    return hub_dir() / POLICY_FILE


def take(hub: Hub) -> str | None:
    path = policy_path()
    try:
        data = hub.call("GET", paths.GUARD_POLICY)
    except HubError as exc:
        if exc.status == 404:
            path.unlink(missing_ok=True)
        return None
    try:
        Policy.from_json(data)
        JsonFile(path, mode=0o644, durable=False, separators=(",", ":")).write(data)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return f"guard policy not kept: {exc}"
    return None


def _unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value


def _where(command: str, cwd: str) -> str:
    found = cwd
    for match in CD.finditer(command):
        found = os.path.join(found, os.path.expanduser(_unquote(match["dir"])))
    if match := GIT_DIR.search(command):
        found = os.path.join(found, os.path.expanduser(_unquote(match["dir"])))
    return found


def _files(command: str, where: str) -> list[str]:
    texts = []
    for match in FILE_FLAG.finditer(command):
        name = os.path.expanduser(_unquote(match["file"]))
        if name == "-":
            continue
        try:
            texts.append(Path(where, name).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return texts


def _push_refs(rest: str) -> tuple[str | None, list[str], list[str]]:
    rest = REDIRECT.split(rest, maxsplit=1)[0]
    try:
        args = shlex.split(rest)
    except ValueError:
        args = rest.split()
    words, deleting, valued = [], False, False
    for arg in args:
        if valued:
            valued = False
        elif arg in PUSH_VALUED:
            valued = True
        elif arg in DELETE_FLAGS:
            deleting = True
        elif not arg.startswith("-"):
            words.append(arg)
    remote, specs = (words[0], [w for w in words[1:] if w != "tag"]) if words else (None, [])
    if deleting:
        return remote, [], specs
    if not specs:
        return remote, ["HEAD"], []
    deleted = [spec for spec in specs if spec.lstrip("+").startswith(":") and spec.lstrip("+") != ":"]
    sources = [spec.lstrip("+").split(":", 1)[0] or "HEAD" for spec in specs if spec not in deleted]
    return remote, sources, deleted


def _without(text: str, words: list[str]) -> str:
    for word in words:
        text = re.sub(rf"(?<!\S)([\"']?){re.escape(word)}\1(?!\S)", "", text)
    return text


def check_command(policy: Policy, command: str, cwd: str) -> str | None:
    committing, pushes, writing = COMMIT.search(command), list(PUSH.finditer(command)), GH.search(command)
    if not (committing or pushes or writing):
        return None
    where = _where(command, cwd)
    named = REPO_FLAG.search(command) if writing else None
    url = named["repo"] if named and policy.guards(named["repo"]) else None
    if url is None and (committing or pushes or not named):
        url = guard_check.guarded_remote(policy, where)
    if url is None:
        return None
    shown, reads = command, []
    for push in reversed(pushes):
        remote, sources, deleted = _push_refs(push["rest"])
        reads += [(source, remote) for source in sources]
        shown = shown[: push.start("rest")] + _without(push["rest"], deleted) + shown[push.end("rest") :]
    texts = [shown, *_files(command, where)]
    said = list(texts)
    try:
        for source, remote in reads:
            messages, lines = guard_check.outgoing_parts(where, source, remote=remote)
            texts += [*messages, *lines]
            said += messages
        guard_check.check_text(policy, "\n".join(texts), f"this command (it writes to {url})")
        guard_check.check_language(policy, url, "\n".join(said), f"this command (it writes to {url})")
        if writing:  # GitHub reads a mention in what gh writes, not in a commit message
            guard_check.check_mentions(
                policy, "\n".join([command, *_files(command, where)]), f"this command (it writes to {url})"
            )
    except guard_check.Refused as exc:
        return str(exc)
    return None


def reason_to_deny(payload: dict) -> str | None:
    tool_input = payload.get("tool_input") or {}
    command = tool_input.get("command") if payload.get("tool_name") == "Bash" else None
    policy = guard_check.load(policy_path()) if isinstance(command, str) else None
    return check_command(policy, command, str(payload.get("cwd") or os.getcwd())) if policy else None
