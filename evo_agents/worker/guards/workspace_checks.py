"""The checks of a whole JavaScript workspace the agent of a plan run may not start while it works."""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path, PurePosixPath

from evo_agents.infra.files import JsonFile
from evo_agents.worker.guards.command_classes import SHELLS, shell_script, steps

MAX_DEPTH = 6
MAX_UP = 12
MAX_PACKAGE_BYTES = 1_000_000
MAX_WHAT = 240
TIMEOUTS = frozenset({"timeout", "gtimeout"})
WRAPPERS = frozenset({"nohup", "setsid", "stdbuf", "nice", "ionice", "time"})
WRAPPER_VALUED = frozenset({"-n", "-c", "-s", "-k", "--signal", "--kill-after", "--adjustment", "--class"})
REDIRECT = re.compile(r"^(\d*|&)(>>?|<)$")
REDIRECTED = re.compile(r"^(\d*|&)(>>?|<)\S")
ROOT_FILES = ("pnpm-workspace.yaml", "turbo.json", "nx.json", "lerna.json")
HEAVY = frozenset(
    {"tsc", "tsgo", "vue-tsc", "vitest", "jest", "mocha", "eslint", "playwright", "tsup", "vite", "next", "turbo"}
)
TURBO_OTHER = frozenset(
    {
        "login",
        "logout",
        "link",
        "unlink",
        "prune",
        "gen",
        "generate",
        "daemon",
        "telemetry",
        "ls",
        "query",
        "info",
        "scan",
        "bin",
        "completion",
        "boundaries",
        "devtools",
        "config",
        "docs",
    }
)
PNPM_VALUED = frozenset(
    {
        "-C",
        "--dir",
        "--filter",
        "-F",
        "--filter-prod",
        "--reporter",
        "--workspace-concurrency",
        "--resume-from",
        "--test-pattern",
        "--changed-files-ignore-pattern",
        "--loglevel",
    }
)
PNPM_BUILTINS = frozenset(
    {
        "install",
        "i",
        "add",
        "remove",
        "rm",
        "un",
        "uninstall",
        "update",
        "up",
        "upgrade",
        "list",
        "ls",
        "ll",
        "la",
        "why",
        "outdated",
        "publish",
        "pack",
        "link",
        "ln",
        "unlink",
        "rebuild",
        "rb",
        "prune",
        "store",
        "fetch",
        "audit",
        "licenses",
        "import",
        "init",
        "create",
        "deploy",
        "env",
        "setup",
        "config",
        "c",
        "root",
        "bin",
        "doctor",
        "server",
        "patch",
        "patch-commit",
        "approve-builds",
        "dedupe",
        "cache",
        "help",
        "completion",
        "self-update",
        "install-test",
        "it",
        "view",
        "info",
        "login",
        "logout",
        "whoami",
    }
)
NPM_SCRIPTS = frozenset({"test", "t", "tst", "start", "stop", "restart"})
YARN_BUILTINS = frozenset(
    {
        "install",
        "add",
        "remove",
        "up",
        "upgrade",
        "info",
        "why",
        "init",
        "set",
        "config",
        "cache",
        "constraints",
        "dedupe",
        "explain",
        "npm",
        "pack",
        "patch",
        "plugin",
        "rebuild",
        "stage",
        "link",
        "unlink",
        "version",
        "node",
        "bin",
        "list",
        "outdated",
        "audit",
        "global",
        "login",
        "logout",
        "publish",
    }
)
BUN_BUILTINS = frozenset(
    {"install", "i", "add", "remove", "rm", "update", "outdated", "pm", "link", "unlink", "build", "init", "create",
     "upgrade", "test", "publish", "patch", "audit", "info"}
)  # fmt: skip
REFUSAL = (
    "This plan run would run the checks of every package of a JavaScript workspace ({what}). Typecheck and test the "
    "packages you changed: `pnpm --filter PACKAGE typecheck`, `turbo run typecheck --filter PACKAGE`, or the "
    "package's own script from its directory. The whole workspace (`pnpm check`, `turbo run` without `--filter`, "
    "`pnpm -r`) runs in CI on the pull request: here it takes gigabytes of memory for as long as it runs, in the "
    "foreground or the background, and stalls every run of the worker. When the step's verify names it, run that "
    "once with `evo-agents worker step KEY verify`."
)


def _what(text: str) -> str:
    return text if len(text) <= MAX_WHAT else text[: MAX_WHAT - 3] + "..."


def _base(word: str) -> str:
    return PurePosixPath(word).name


def _bare(words: list[str]) -> list[str]:
    index = 0
    while index < len(words):
        name = _base(words[index])
        if name not in TIMEOUTS and name not in WRAPPERS:
            break
        index += 1
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in WRAPPER_VALUED else 1
        if name in TIMEOUTS:
            index += 1
    kept, skip = [], False
    for word in words[index:]:
        if skip:
            skip = False
        elif REDIRECT.match(word):
            skip = True
        elif not REDIRECTED.match(word):
            kept.append(word)
    return kept


def _resolve(here: Path | None, target: str | None) -> Path | None:
    if not target or "$" in target or "`" in target or target == "-":
        return None
    if target.startswith("~"):
        target = os.path.expanduser(target)
    if os.path.isabs(target):
        return Path(os.path.normpath(target))
    return Path(os.path.normpath(here / target)) if here is not None else None


def _cd(here: Path | None, args: list[str]) -> Path | None:
    targets = [word for word in args if not word.startswith("-")]
    return _resolve(here, targets[0] if targets else "~")


def _package(here: Path | None) -> tuple[Path, dict] | None:
    directory = here
    for _ in range(MAX_UP):
        if directory is None:
            return None
        path = directory / "package.json"
        try:
            if path.is_file() and path.stat().st_size <= MAX_PACKAGE_BYTES:
                data = JsonFile(path).read()
                return (directory, data) if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None
        if directory.parent == directory:
            return None
        directory = directory.parent
    return None


def _is_root(directory: Path) -> bool:
    if any((directory / name).is_file() for name in ROOT_FILES):
        return True
    found = _package(directory)
    return found is not None and found[0] == directory and bool(found[1].get("workspaces"))


def _workspace_root(here: Path | None) -> Path | None:
    directory = here
    for _ in range(MAX_UP):
        if directory is None:
            return None
        if (directory / "pnpm-workspace.yaml").is_file():
            return directory
        if directory.parent == directory:
            return None
        directory = directory.parent
    return None


def _filtered(values: list[str]) -> bool:
    return any(value and not value.startswith("!") for value in values)


def _options(args: list[str], valued: frozenset[str]) -> tuple[dict[str, list[str]], list[int]]:
    options: dict[str, list[str]] = {}
    plain: list[int] = []
    index = 0
    while index < len(args):
        word = args[index]
        if word == "--":
            plain += range(index + 1, len(args))
            break
        if word.startswith("-") and len(word) > 1:
            name, equals, value = word.partition("=")
            if equals:
                options.setdefault(name, []).append(value)
            elif name in valued and index + 1 < len(args):
                options.setdefault(name, []).append(args[index + 1])
                index += 1
            else:
                options.setdefault(name, []).append("")
        else:
            plain.append(index)
        index += 1
    return options, plain


def _values(options: dict[str, list[str]], *names: str) -> list[str] | None:
    found = [value for name in names for value in options.get(name, [])]
    return found if any(name in options for name in names) else None


class _Reader:
    def __init__(self) -> None:
        self.read: set[tuple[Path, str]] = set()

    def command(self, command: str, here: Path | None, depth: int) -> str | None:
        if depth > MAX_DEPTH:
            return None
        saved: list[Path | None] = []
        for step in steps(command):
            if step == "(":
                saved.append(here)
                continue
            if step == ")":
                here = saved.pop() if saved else here
                continue
            words = _bare(step) if isinstance(step, list) else []
            if not words:
                continue
            name = _base(words[0])
            if name in ("cd", "pushd"):
                here = _cd(here, words[1:])
                continue
            if name in SHELLS:
                script = shell_script(words)
                found = self.command(script, here, depth + 1) if script else None
            else:
                found = self.run(words, here, depth)
            if found:
                return found
        return None

    def run(self, words: list[str], here: Path | None, depth: int) -> str | None:
        if depth > MAX_DEPTH or not words:
            return None
        name = _base(words[0])
        args = words[1:]
        if name in ("npx", "pnpx", "bunx"):
            return self._npx(args, here, depth)
        if name == "turbo":
            return _turbo(words)
        if name == "nx" and "run-many" in args[:2]:
            options, _ = _options(args, frozenset({"-p", "--projects", "-t", "--target", "--targets"}))
            return None if _values(options, "-p", "--projects") else _what(" ".join(words))
        if name == "lerna" and args[:1] in (["run"], ["exec"]):
            options, _ = _options(args, frozenset({"--scope", "--since", "--ignore", "--concurrency"}))
            return None if _values(options, "--scope", "--since") is not None else _what(" ".join(words))
        if name in ("tsc", "tsgo", "vue-tsc"):
            return self._tsc(words, here)
        if name == "pnpm":
            return self._pnpm(words, here, depth)
        if name == "npm":
            return self._npm(words, here, depth)
        if name == "yarn":
            return self._yarn(words, here, depth)
        if name == "bun":
            return self._bun(words, here, depth)
        if name in ("run-s", "run-p", "npm-run-all"):
            return self._run_all(words, here, depth)
        return None

    def _npx(self, args: list[str], here: Path | None, depth: int) -> str | None:
        index = 0
        while index < len(args) and args[index].startswith("-"):
            if args[index] in ("-c", "--call") and index + 1 < len(args):
                return self.command(args[index + 1], here, depth + 1)
            index += 2 if args[index] in ("-p", "--package") else 1
        return self.run(args[index:], here, depth + 1)

    def _tsc(self, words: list[str], here: Path | None) -> str | None:
        if "-b" not in words and "--build" not in words:
            return None
        if here is None or not _is_root(here):
            return None
        projects = [word for word in words[1:] if not word.startswith("-")]
        if all(_base(word).startswith("tsconfig") and "/" not in word.strip("./") for word in projects):
            return _what(" ".join(words))
        return None

    def script(self, here: Path | None, name: str, depth: int) -> str | None:
        found = _package(here)
        if found is None:
            return None
        directory, data = found
        scripts = data.get("scripts")
        body = scripts.get(name) if isinstance(scripts, dict) else None
        if not isinstance(body, str) or (directory, name) in self.read:
            return None
        self.read.add((directory, name))
        inner = self.command(body, directory, depth + 1)
        return f"script {name} runs {inner}" if inner else None

    def _scripted(self, words: list[str], here: Path | None, name: str, depth: int) -> str | None:
        inner = self.script(here, name, depth)
        return _what(f"{' '.join(words)}: {inner}") if inner else None

    def _has_script(self, here: Path | None, name: str) -> bool:
        found = _package(here)
        scripts = found[1].get("scripts") if found else None
        return isinstance(scripts, dict) and name in scripts

    def _pnpm(self, words: list[str], here: Path | None, depth: int) -> str | None:
        args = words[1:]
        options, plain = _options(args, PNPM_VALUED)
        directory = _values(options, "-C", "--dir")
        if directory:
            here = _resolve(here, directory[-1])
        if "-w" in options or "--workspace-root" in options:
            here = _workspace_root(here)
        recursive = "-r" in options or "--recursive" in options
        if plain and args[plain[0]] == "recursive":
            recursive, plain = True, plain[1:]
        filters = _values(options, "--filter", "-F", "--filter-prod") or []
        if not plain or args[plain[0]] in PNPM_BUILTINS:
            return None
        command = args[plain[0]]
        after = args[plain[1] :] if len(plain) > 1 else []
        if command in ("exec", "dlx"):
            if recursive and not _filtered(filters):
                return _what(" ".join(words)) if after and _base(after[0]) in HEAVY else None
            return self.run(after, here, depth + 1)
        if recursive and not _filtered(filters):
            return _what(" ".join(words))
        if filters:
            return None
        if command in ("run", "run-script"):
            return self._scripted(words, here, after[0], depth) if after else None
        if self._has_script(here, command):
            return self._scripted(words, here, command, depth)
        return self.run(args[plain[0] :], here, depth + 1)

    def _npm(self, words: list[str], here: Path | None, depth: int) -> str | None:
        args = words[1:]
        options, plain = _options(args, frozenset({"--prefix", "-w", "--workspace", "-C"}))
        prefix = _values(options, "--prefix", "-C")
        if prefix:
            here = _resolve(here, prefix[-1])
        every = any(
            values[-1] in ("", "true") for name, values in options.items() if name in ("--workspaces", "--ws", "-ws")
        )
        if not plain:
            return None
        command = args[plain[0]]
        after = args[plain[1] :] if len(plain) > 1 else []
        if command not in ("run", "run-script", "rum", "urn", "exec", "x") and command not in NPM_SCRIPTS:
            return None
        if _values(options, "-w", "--workspace"):
            return None
        if every:
            return _what(" ".join(words))
        if command in ("exec", "x"):
            return self.run(after, here, depth + 1)
        script = command if command in NPM_SCRIPTS else (after[0] if after else None)
        if script is None:
            return None
        return self._scripted(words, here, {"t": "test", "tst": "test"}.get(script, script), depth)

    def _yarn(self, words: list[str], here: Path | None, depth: int) -> str | None:
        args = words[1:]
        options, plain = _options(args, frozenset({"--cwd", "--from", "--include", "--exclude"}))
        directory = _values(options, "--cwd")
        if directory:
            here = _resolve(here, directory[-1])
        if not plain:
            return None
        command = args[plain[0]]
        rest = [args[index] for index in plain[1:]]
        if command == "workspaces":
            if rest[:1] == ["run"]:
                return _what(" ".join(words))
            if rest[:1] == ["foreach"]:
                narrowed = _values(options, "--since", "--from", "--include")
                return None if narrowed is not None else _what(" ".join(words))
            return None
        if command == "workspace" or command in YARN_BUILTINS:
            return None
        if command in ("exec", "dlx"):
            return self.run(args[plain[1] :] if len(plain) > 1 else [], here, depth + 1)
        at = plain[0]
        if command == "run":
            if not rest:
                return None
            command, at = rest[0], plain[1]
        if self._has_script(here, command):
            return self._scripted(words, here, command, depth)
        return self.run(args[at:], here, depth + 1)

    def _bun(self, words: list[str], here: Path | None, depth: int) -> str | None:
        args = words[1:]
        options, plain = _options(args, frozenset({"--cwd", "--filter", "-F"}))
        directory = _values(options, "--cwd")
        if directory:
            here = _resolve(here, directory[-1])
        if not plain or args[plain[0]] in BUN_BUILTINS or _values(options, "--filter", "-F"):
            return None
        command = args[plain[0]]
        if command == "x":
            return self.run(args[plain[1] :] if len(plain) > 1 else [], here, depth + 1)
        if command == "run":
            if len(plain) < 2:
                return None
            command = args[plain[1]]
        return self._scripted(words, here, command, depth) if self._has_script(here, command) else None

    def _run_all(self, words: list[str], here: Path | None, depth: int) -> str | None:
        found = _package(here)
        scripts = found[1].get("scripts") if found else None
        if not isinstance(scripts, dict):
            return None
        for pattern in (word for word in words[1:] if not word.startswith("-")):
            for name in scripts:
                if fnmatch.fnmatchcase(name, pattern):
                    inner = self.script(here, name, depth)
                    if inner:
                        return _what(f"{' '.join(words)}: {inner}")
        return None


def _turbo(words: list[str]) -> str | None:
    args = words[1:]
    options, plain = _options(args, frozenset({"--filter", "-F"}))
    if _filtered(_values(options, "--filter", "-F") or []) or "--affected" in options:
        return None
    if not plain or args[plain[0]] in TURBO_OTHER:
        return None
    if args[plain[0]] in ("run", "watch") and len(plain) < 2:
        return None
    return _what(" ".join(words))


def whole_workspace(command: str, cwd: str | os.PathLike | None = None) -> str | None:
    here = Path(os.path.normpath(cwd)) if cwd else None
    return _Reader().command(command, here, 0)
