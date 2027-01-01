"""The guards of the private names on a machine: git hooks, the ``gh`` shim and pushes (``docs/guard.md``).
Standard library only, besides ``evo_agents.private_names``, since a git hook starts a Python for each commit and push;
the shim imports the run's socket client only to ask for the run's GitHub token."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from evo_agents.infra.git import Git, GitError, GitFailed, GitTimeout
from evo_agents.private_names import Hit, Policy, language_hits, language_refusal, mention_refusal, refusal

ENV = "EVO_GUARD_POLICY"
SHIM_ENV = "EVO_GUARD_SHIM"
RUN_ENV = "EVO_RUN_ID"
TOKEN_ENVS = ("GH_TOKEN", "GITHUB_TOKEN")
GITHUB_HOST = "github.com"
SHOW_TOKEN_FLAGS = {"-t", "--show-token"}
MAX_COMMITS = 500
MAX_TEXT_BYTES = 20_000_000
MARK = "\x00evo-guard\x00"  # what git writes for MARK_FORMAT: a NUL never starts a line of a diff
MARK_FORMAT = "%x00evo-guard%x00"
GIT_TIMEOUT = 60.0
ZERO = "0" * 40
REFUSED = 1


class Refused(Exception):
    pass


class Unread(Refused):
    pass


def load(path: str | os.PathLike | None = None) -> Policy | None:
    name = path if path is not None else os.environ.get(ENV)
    if not name:
        return None
    try:
        found = Policy.from_json(json.loads(Path(name).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found if found.applies() else None


def _repo(cwd: str | os.PathLike) -> Git:
    return Git(cwd, timeout=GIT_TIMEOUT, encoding=None, chdir=True)


def _exit(exc: GitError) -> int:
    return exc.returncode if isinstance(exc, GitFailed) else 1


def push_remote(cwd: str | os.PathLike) -> str:
    branch = _repo(cwd).read("symbolic-ref", "--quiet", "--short", "HEAD") or ""
    keys = [f"branch.{branch.strip()}.pushRemote"] if branch.strip() else []
    keys += ["remote.pushDefault", *([f"branch.{branch.strip()}.remote"] if keys else [])]
    for key in keys:
        value = _repo(cwd).read("config", "--get", key) or ""
        if value.strip() and value.strip() != ".":
            return value.strip()
    return "origin"


def remote_urls(cwd: str | os.PathLike) -> list[str]:
    out = _repo(cwd).read("remote", "-v") or ""
    return list(dict.fromkeys(line.split()[1] for line in out.splitlines() if len(line.split()) >= 2))


def guarded_remote(policy: Policy, cwd: str | os.PathLike) -> str | None:
    return next((url for url in remote_urls(cwd) if policy.guards(url)), None)


def _clip(text: str) -> str:
    raw = text.encode(errors="replace")
    return text if len(raw) <= MAX_TEXT_BYTES else raw[:MAX_TEXT_BYTES].decode(errors="ignore")


def no_commit(source: str | None) -> bool:
    return not source or (len(source) in (40, 64) and not source.strip("0"))


def outgoing(cwd: str | os.PathLike, source: str, *, remote: str | None = None, base: str | None = None) -> str:
    messages, lines = outgoing_parts(cwd, source, remote=remote, base=base)
    return _clip("\n".join(messages + lines))


def outgoing_parts(
    cwd: str | os.PathLike, source: str, *, remote: str | None = None, base: str | None = None
) -> tuple[list[str], list[str]]:
    if no_commit(source):
        return [], []
    if not no_commit(base) and _repo(cwd).ok("cat-file", "-e", f"{base}^{{commit}}"):
        since = [f"{base}..{source}"]
    else:  # a remote given as a URL matches no ref, so every commit of source is read
        since = [source, "--not", f"--remotes={remote or push_remote(cwd)}"]
    args = ["log", "-p", "--no-color", "--no-ext-diff", f"--max-count={MAX_COMMITS}", f"--format={MARK_FORMAT}%H%n%B"]
    try:
        out = _repo(cwd).out(*args, *since)
    except GitError as exc:
        reason = "ran out of time" if isinstance(exc, GitTimeout) else f"failed (exit {_exit(exc)})"
        raise Unread(
            f"the guard could not read what the push of {source} sends: git log {reason}; push refused"
        ) from None
    messages, kept = [], []
    for chunk in out.split(MARK)[1:]:
        message, diff_start, diff = chunk.partition("\ndiff --git ")
        messages.append(message.partition("\n")[2])
        for line in (diff_start + diff).splitlines():
            if line.startswith("+"):
                kept.append(line[1:])
            elif line.startswith(("rename to ", "copy to ")):
                kept.append(line)
    return messages, kept


def check_text(policy: Policy, text: str, where: str) -> None:
    hits: list[Hit] = policy.matcher().find(text)
    if hits:
        raise Refused(refusal(hits, where))


def check_language(policy: Policy, url: str, text: str, where: str) -> None:
    language = policy.language(url)
    hits = language_hits(text, language)
    if hits and language:
        raise Refused(language_refusal(hits, where, language))


def check_mentions(policy: Policy, text: str, where: str) -> None:
    hits = policy.mention_hits(text)
    if hits:
        raise Refused(mention_refusal(hits, where))


def check_sent(policy: Policy, url: str, ref: str, messages: list[str], lines: list[str], where: str) -> None:
    check_text(policy, _clip("\n".join([ref, *messages, *lines])), where)
    check_language(policy, url, "\n".join(messages), f"a commit message of {where}")


def check_push(
    policy: Policy,
    cwd: str | os.PathLike,
    url: str,
    updates: list[tuple[str, str, str, str]],
    *,
    remote: str | None = None,
) -> None:
    if not policy.guards(url):
        return
    for local_ref, local_sha, remote_ref, remote_sha in updates:
        if no_commit(local_sha):
            continue
        messages, lines = outgoing_parts(cwd, local_sha, remote=remote or url, base=remote_sha)
        check_sent(policy, url, remote_ref, messages, lines, f"the push of {local_ref} to {url}")


def check_message(policy: Policy, cwd: str | os.PathLike, path: str) -> None:
    url = guarded_remote(policy, cwd)
    if url is None:
        return
    try:
        message = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    text = "\n".join(line for line in message.splitlines() if not line.startswith("#"))
    check_text(policy, text, f"the commit message (the checkout pushes to {url})")
    check_language(policy, url, text, f"the commit message (the checkout pushes to {url})")


def hook(name: str, args: list[str], stdin: str) -> int:
    policy = load()
    if policy is None:
        return 0
    cwd = os.getcwd()
    try:
        if name == "commit-msg" and args:
            check_message(policy, cwd, args[0])
        elif name == "pre-push" and len(args) >= 2:
            updates = [tuple(line.split()) for line in stdin.splitlines() if len(line.split()) == 4]
            check_push(policy, cwd, args[1], updates, remote=args[0])  # type: ignore[arg-type]
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        return REFUSED
    return 0


TEXT_FLAGS = {"--title", "-t", "--body", "-b", "--notes", "-n", "--subject"}
FILE_FLAGS = {"--body-file", "-F", "--notes-file"}
REPO_FLAGS = {"--repo", "-R"}
API_VALUED = {"-X", "--method", "-H", "--header", "-f", "-F", "--field", "--raw-field", "--input", "-q", "--jq", "-t"}
API_VALUED |= {"--template", "-p", "--preview", "--hostname", "--cache"}
GRAPHQL_MUTATION = re.compile(r"\bmutation\b")
GRAPHQL_FIELD = re.compile(r"^(owner|name|repo) ([\w.-]+)$", re.MULTILINE)
WRITES = {
    "pr": {"create", "edit", "comment", "review", "merge"},
    "issue": {"create", "edit", "comment"},
    "release": {"create", "edit"},
}


def _value(args: list[str], i: int) -> tuple[str | None, str | None, int]:
    arg = args[i]
    if arg.startswith("--") and "=" in arg:
        flag, value = arg.split("=", 1)
        return flag, value, i + 1
    if arg in TEXT_FLAGS | FILE_FLAGS | REPO_FLAGS | {"-f", "--field", "--raw-field", "--input"}:
        return arg, (args[i + 1] if i + 1 < len(args) else None), i + 2
    if len(arg) > 2 and arg[0] == "-" and arg[1] != "-" and arg[:2] in TEXT_FLAGS | FILE_FLAGS | REPO_FLAGS | {"-f"}:
        return arg[:2], arg[2:], i + 1
    return None, None, i + 1


def _read(name: str, stdin: list[str | None]) -> str:
    if name == "-":
        if stdin[0] is None:
            stdin[0] = sys.stdin.read()
        return stdin[0]
    try:
        return Path(name).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def gh_texts(args: list[str], stdin: list[str | None]) -> tuple[str | None, list[str]] | None:
    words = [a for a in args if not a.startswith("-")]
    if not words:
        return None
    group, endpoint = words[0], None
    if group == "api":
        endpoint = _api_endpoint(args)
        if endpoint is None:
            return None
        repo = endpoint if "/" in endpoint else None
    elif len(words) >= 2 and words[1] in WRITES.get(group, set()):
        repo = None
    else:
        return None
    texts: list[str] = []
    i = 1
    while i < len(args):
        flag, value, i = _value(args, i)
        if flag is None or value is None:
            continue
        if flag in REPO_FLAGS:
            repo = value
        elif flag in TEXT_FLAGS:
            texts.append(value)
        elif flag in FILE_FLAGS and group != "api":
            texts.append(_read(value, stdin))
        elif flag in {"-f", "--field", "--raw-field", "-F"} and group == "api":
            key, _, val = value.partition("=")
            texts.append(_read(val[1:], stdin) if val.startswith("@") else f"{key} {val}")
        elif flag == "--input":
            texts.append(_read(value, stdin))
    if endpoint == "graphql":
        if not any(GRAPHQL_MUTATION.search(text) for text in texts):
            return None
        repo = _graphql_repo(texts)
    return repo, texts


def _api_endpoint(args: list[str]) -> str | None:
    endpoint, i = "", 1
    while i < len(args):
        if args[i] in API_VALUED:
            i += 2
        elif args[i].startswith("-"):
            i += 1
        else:
            endpoint = args[i]
            break
    parts = endpoint.strip("/").split("/")
    if parts == ["graphql"]:
        return "graphql"
    if len(parts) >= 3 and parts[0] == "repos":
        return "" if "{" in parts[1] or "{" in parts[2] else f"{parts[1]}/{parts[2]}"
    return None


def _graphql_repo(texts: list[str]) -> str | None:
    fields = dict(GRAPHQL_FIELD.findall("\n".join(texts)))
    owner, name = fields.get("owner"), fields.get("name") or fields.get("repo")
    return f"{owner}/{name}" if owner and name else None


def gh_check(policy: Policy, args: list[str], cwd: str | os.PathLike, stdin: list[str | None]) -> None:
    found = gh_texts(args, stdin)
    if found is None:
        return
    repo, texts = found
    repo = repo or os.environ.get("GH_REPO") or None
    url = repo if repo and policy.guards(repo) else (None if repo else guarded_remote(policy, cwd))
    if url is None:
        return
    where = f"the text of `gh {' '.join(args[:2])}` for {url}"
    check_text(policy, "\n".join(texts), where)
    check_language(policy, url, "\n".join(texts), where)
    check_mentions(policy, "\n".join(texts), where)


def real_gh() -> str | None:
    shim = os.environ.get(SHIM_ENV)
    shim_real = os.path.realpath(shim) if shim else None
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and os.path.realpath(d) != shim_real]
    return shutil.which("gh", path=os.pathsep.join(dirs))


def gh_repo(args: list[str], cwd: str | os.PathLike, environ: Mapping[str, str]) -> str | None:
    i = 0
    while i < len(args):
        flag, value, i = _value(args, i)
        if flag in REPO_FLAGS and value:
            return value
    if [a for a in args if not a.startswith("-")][:1] == ["api"]:
        endpoint = _api_endpoint(args)
        if endpoint and "/" in endpoint:
            return endpoint
    return environ.get("GH_REPO") or _repo(cwd).value("remote", "get-url", "origin")


def host_path(repo: str) -> tuple[str, str] | None:
    text = repo.strip()
    if m := re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.+)$", text):
        host, path = m.group(1), m.group(2)
    elif m := re.match(r"^(?:[^@/]+@)?([^/:]+):(?!\d+/)(.+)$", text):
        host, path = m.group(1), m.group(2)
    else:
        parts = text.strip("/").split("/")
        if len(parts) == 2 and all(parts):
            host, path = GITHUB_HOST, "/".join(parts)
        elif len(parts) == 3 and all(parts):
            host, path = parts[0], "/".join(parts[1:])
        else:
            return None
    path = path.strip("/").removesuffix(".git")
    return host.lower(), path


def takes_run_token(args: list[str]) -> bool:
    words = [a for a in args if not a.startswith("-")]
    if words[:1] != ["auth"]:
        return True
    return words[1:2] == ["status"] and not SHOW_TOKEN_FLAGS & {a.split("=", 1)[0] for a in args}


def run_token(args: list[str], cwd: str | os.PathLike, environ: Mapping[str, str] = os.environ) -> str | None:
    run = environ.get(RUN_ENV, "")
    if any(environ.get(name) for name in TOKEN_ENVS) or not run.isdigit() or not takes_run_token(args):
        return None
    repo = gh_repo(args, cwd, environ)
    found = host_path(repo) if repo else None
    host, path = found if found else ((environ.get("GH_HOST") or GITHUB_HOST).lower(), "")
    if host != GITHUB_HOST:
        return None
    try:
        from evo_agents.worker.credentials import commands
    except ImportError:
        return None
    answer = commands.git_ask(int(run), {"protocol": "https", "host": host, "path": path})
    password = answer.get("password") if answer else None
    return password if commands.line_safe(password) else None


def gh(args: list[str]) -> int:
    stdin: list[str | None] = [None]
    policy = load()
    if policy is not None:
        try:
            gh_check(policy, args, os.getcwd(), stdin)
        except Refused as exc:
            print(str(exc), file=sys.stderr)
            return REFUSED
    found = real_gh()
    if found is None:
        print("gh: command not found", file=sys.stderr)
        return 127
    token = run_token(args, os.getcwd())
    env = None if token is None else {**os.environ, "GH_TOKEN": token}
    if stdin[0] is None:
        if env is None:
            os.execv(found, [found, *args])
        os.execve(found, [found, *args], env)
    return subprocess.run([found, *args], input=stdin[0], text=True, check=False, env=env).returncode


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["hook"] and len(args) >= 2:
        stdin = sys.stdin.read() if args[1] == "pre-push" else ""
        return hook(args[1], args[2:], stdin)
    if args[:1] == ["gh"]:
        return gh(args[1:])
    if args[:1] == ["check"]:
        rest, repo = args[1:], None
        if rest[:1] == ["--repo"] and len(rest) >= 2:
            repo, rest = rest[1], rest[2:]
        policy = load()
        if policy is None:
            print("no guard policy here", file=sys.stderr)
            return 0
        text = Path(rest[0]).read_text(encoding="utf-8", errors="replace") if rest else sys.stdin.read()
        if repo is not None and not policy.guards(repo):
            return 0
        try:
            check_text(policy, text, "the text")
            if repo is not None:
                check_language(policy, repo, text, "the text")
        except Refused as exc:
            print(str(exc), file=sys.stderr)
            return REFUSED
        return 0
    print(
        "usage: python -m evo_agents.guard_check hook NAME ARGS | gh ARGS | check [--repo URL] [FILE]", file=sys.stderr
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
