"""``evo-agents kg hook post-search``: after a grep, adds what the project graph links to the lines it matched."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from evo_agents.kg.grep import command as grep_command
from evo_agents.kg.hook_scope import scope_for

SINK = "claude-code@anthropic"
BUDGET = 1.0
MAX_OUTPUT_LINES = 5000
MAX_FILES = 100
MAX_TEXT = 400
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PREFIXED = re.compile(r"(.+?):(\d+):")
FIRST_COLON = re.compile(r"([^:]+):")
DRIVE = re.compile(r"[A-Za-z]:[\\/]")
WINDOWS = os.name == "nt"
BARE = re.compile(r"(\d+)(?::|$)")
OFF = ("0", "false", "off", "no")
NOTE = (
    "evo-kg: what the project graph links to the code this search matched (callers, tests, plan steps); "
    "kg_context or kg_impact with an id gives more:"
)

Ask = Callable[[str, dict, float], list[str]]


class Timeout(Exception):
    pass


@dataclass
class Output:
    lines: list[str]
    base: str | None
    paths: list[str] = field(default_factory=list)
    numbered: bool | None = None
    count: bool = False


def enabled(env=None) -> bool:
    value = (os.environ if env is None else env).get("EVO_KG_GREP_HINTS", "")
    return value.strip().lower() not in OFF


def read_output(event: dict, only: str | None = None) -> Output | None:
    tool, given, response = event.get("tool_name"), event.get("tool_input"), event.get("tool_response")
    if not isinstance(given, dict) or not isinstance(response, dict):
        return None
    cwd = event.get("cwd")
    base = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    if tool == "Bash":
        call = grep_command.parse(given.get("command"), base, only)
        stdout = response.get("stdout")
        if call is None or not isinstance(stdout, str) or response.get("interrupted"):
            return None
        return Output(_lines(stdout), call.base, call.paths, call.numbered, call.count)
    if tool == "Grep":
        path = given.get("path")
        paths = [path] if isinstance(path, str) and path else []
        content, names = response.get("content"), response.get("filenames")
        if isinstance(content, str) and content:
            return Output(_lines(content), base, paths, None, response.get("mode") == "count")
        if isinstance(names, list):
            return Output([n for n in names[:MAX_OUTPUT_LINES] if isinstance(n, str)], base, paths)
    return None


def _lines(text: str) -> list[str]:
    return [ANSI.sub("", line) for line in text.split("\n", MAX_OUTPUT_LINES)[:MAX_OUTPUT_LINES] if line]


@dataclass
class Line:
    whole: str
    path: str | None = None
    number: int | None = None
    text: str = ""
    bare: int | None = None
    bare_text: str = ""


def parse_line(text: str, numbered: bool | None, count: bool) -> Line | None:
    line = Line(text)
    bare = BARE.match(text)
    if bare:
        if count and int(bare[1]) == 0:
            return None
        if numbered is not False or count:
            line.bare, line.bare_text = int(bare[1]), text[bare.end() :]
        return line
    found = PREFIXED.match(text) if numbered is not False and not count else None
    if found:
        line.path, line.number, line.text = found[1], int(found[2]), text[found.end() :]
        return line
    start = 3 if WINDOWS and DRIVE.match(text) else 0
    found = FIRST_COLON.match(text, start)
    if found:
        line.path, line.text = text[: found.end(1)], text[found.end() :]
        if count and line.text.strip() == "0":
            return None
    return line


class Paths:
    def __init__(self, roots: list[tuple[str, str]], base: str | None):
        self.roots = roots
        self.base = os.path.realpath(base) if base else None
        self.seen: dict[str, tuple[str, str] | None] = {}

    def __call__(self, raw: str | None) -> tuple[str, str] | None:
        if not raw or len(raw) > 1000:
            return None
        if raw not in self.seen:
            self.seen[raw] = self._resolve(raw)
        return self.seen[raw]

    def _resolve(self, raw: str) -> tuple[str, str] | None:
        target = grep_command.native(raw.strip())
        if not os.path.isabs(target):
            if not self.base:
                return None
            target = os.path.join(self.base, target)
        target = os.path.normpath(target)
        for name, root in self.roots:
            if target.startswith(root + os.sep):
                return name, os.path.relpath(target, root).replace(os.sep, "/")
        return None


def parse_output(output: Output, paths: Paths) -> tuple[list[Line], set[tuple[str, str]]]:
    parsed = [line for line in (parse_line(t, output.numbered, output.count) for t in output.lines) if line]
    wanted: dict[tuple[str, str], None] = {}
    for raw in (*output.paths, *(line.path or (line.whole if line.bare is None else None) for line in parsed)):
        key = paths(raw)
        if key is not None and len(wanted) < MAX_FILES:
            wanted.setdefault(key)
    return parsed, set(wanted)


def matched_lines(output: Output, parsed: list[Line], paths: Paths, files) -> list[tuple]:
    single = [paths(p) for p in output.paths]
    current = single[0] if len(single) == 1 and single[0] in files else None
    hits = []
    for line in parsed:
        named = paths(line.path)
        whole = None if line.path or line.bare is not None else paths(line.whole)
        if named in files:
            hits.append((named, line.number, line.text))
        elif whole in files:
            current = whole
            hits.append((whole, None, ""))
        elif line.bare is not None and current is not None:
            hits.append((current, None if output.count else line.bare, line.bare_text))
    return hits


def request(sink: str, hits: list[tuple]) -> dict:
    files: dict[tuple[str, str], int] = {}
    sent = []
    for key, number, text in hits:
        if key not in files:
            files[key] = len(files)
        sent.append({"file": files[key], "line": number, "text": text[:MAX_TEXT]})
    return {"sink": sink, "files": [{"repo": r, "path": p} for r, p in files], "hits": sent}


def post_search(stdin_text: str, ask: Ask, only: str | None = None, sink: str = SINK, env=None) -> str | None:
    deadline = time.monotonic() + BUDGET
    env = os.environ if env is None else env
    if not enabled(env):
        return None
    try:
        event = json.loads(stdin_text)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("hook_event_name", "PostToolUse") != "PostToolUse":
        return None
    output = read_output(event, only)
    if output is None or not output.lines:
        return None
    scope = scope_for(env)
    if scope is None:
        return None
    paths = Paths(scope.roots, output.base)
    parsed, wanted = parse_output(output, paths)
    hits = matched_lines(output, parsed, paths, wanted)
    if not hits:
        return None
    lines = ask(scope.project, request(sink, hits), deadline)
    return "\n".join([NOTE, *lines]) if lines else None


def add_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument(
        "--only", choices=["rg", "grep"], help="for Bash, answer only when this command leads (one handler per if)"
    )
    parser.add_argument("--sink", default=SINK, help="sink profile whose clearance applies")
    return parser
