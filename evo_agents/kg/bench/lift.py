"""``kg bench lift``: what evo-kg lifts in a coding agent, measured with a control arm (docs/kg-bench.md, "Lift").

A task is a step of a plan of the project that is done, whose commits a checkout resolves (the command line reads them,
``evo_agents.kg.cli.bench.lift``): its question is the step's title with every path-like token masked (``mask``), its
base commit the first parent of the oldest of its commits, its answer the files its commits changed that the base
commit holds, generated files left out (``generated``). Each task runs in two arms, Claude Code headless with the same
model, prompt, turns and answer size:

- ``bare``: Read, Grep, Glob and Bash in a repository that holds the history up to the base commit and nothing after
  it (``workspace``), no MCP server (``--strict-mcp-config``);
- ``kg``: the same, plus one MCP server over stdio whose kg_* tools read the graph ``kg bench build`` makes of the repo
  at the base commit (``graphs.build_graph``, served by ``python -m evo_agents.kg.bench.lift HARNESS``), never the hub.

Memory. One task holds one graph and one Claude Code at a time: the graph is built by a process of its own
(``build_apart``, ``python -m evo_agents.kg.bench.lift build``), so the run never holds a graph in its own memory,
and deleted once the task's arms ended. Each record keeps ``memory``: the most the build's process held (``build_mb``,
its max RSS) and the most the cgroup of the run held while the arm ran, page cache left out (``cgroup_anon_mb``,
``Sampler``), when Linux tells.

``--rerun N`` runs the bare arm again on N of the tasks as ``bare-rerun``: the noise of a measurement. Each run of an
arm scores the files it answered against the task's (``score``): recall@5, precision of all it answered (at most
MAX_FILES), all-files@5; it keeps the tool calls (all, Grep and Read, kg_*), the tokens (input, cache read, cache
write, output), ``total_cost_usd`` as Claude Code reports it at list price, the turns and the time.

Budget. ``cost_max`` is a hard stop: a call starts only with at least MIN_CALL_USD left once the calls in flight have
their share, and runs under ``--max-budget-usd`` of that share (at most ``call_max``), so the spend stays within the
budget up to the turn on which Claude Code sees its share spent. Every result is appended to ``results.jsonl`` of the
work directory as it ends; a run started again on the same directory keeps them and runs only what is missing.

The summary is a bench summary (``run.FORMAT``) of one set, LIFT_SET, and one part, PART: ``arms`` names the arms that
ran, ``cost.usd`` what they cost, each task record's ``method`` is its arm, and ``kg bench compare S S --split lift
--arms bare,kg`` pairs the arms with the bootstrap of ``compare``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from evo_agents import __version__
from evo_agents.infra.git import Git, GitError, GitFailed
from evo_agents.kg import claude_code
from evo_agents.kg.bench import graphs
from evo_agents.kg.bench.datasets import BenchError
from evo_agents.kg.bench.run import FORMAT, evo_ak_sha
from evo_agents.kg.bench.tasks import Task
from evo_agents.kg.ids import utc_now

LIFT_SET = "lift"
PART = "lift"
BARE, KG, RERUN = "bare", "kg", "bare-rerun"
ARMS = (BARE, KG)
MODEL = "claude-sonnet-5-5"
MAX_TURNS = 30
MAX_FILES = 10  # files an arm answers at most, and files a task's answer holds at most
K = 5
PRIMARY = f"recall@{K}"
SERVER = "kg"  # the MCP server of the kg arm: its tools are mcp__kg__kg_search and the rest
BARE_TOOLS = ("Read", "Grep", "Glob", "Bash")
# Bash may not reach past the repository: the hub (evo-agents, evo), GitHub or the network
DENIED = ("Bash(evo-agents:*)", "Bash(evo:*)", "Bash(gh:*)", "Bash(curl:*)", "Bash(wget:*)", "WebFetch", "WebSearch")
CALL_MAX_USD = 2.0
MIN_CALL_USD = 0.05
CALL_TIMEOUT = 900  # seconds
BUILD_TIMEOUT = 3600  # seconds
SAMPLE_SECONDS = 0.5
GENERATED = (  # paths a step changes by running a tool, not by hand
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "*/golden/*",
    "*.min.js",
    "*.d.ts",
    "tests/type_baseline.json",
    "*/.claude-plugin/plugin.json",
)
_PATHLIKE = re.compile(r"^[\w.@~-]*/[\w./@*~-]*$|^[\w-]+(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{0,5}$")
_EDGE = "`'\"()[]{}<>,;:!?"
_FILES = re.compile(r"\{\s*\"files\"\s*:\s*\[.*?\]\s*\}", re.S)
PROMPT = """Find the files of the repository in the current directory that a change must edit to do the task below.
Do not edit, create or delete any file. Look as you see fit, then end your answer with one line of JSON:
{{"files": ["path/of/a/file", ...]}}
with at most {max_files} paths relative to the repository root, the most likely first.

Task: {question}
"""


def mask(title: str) -> str:
    """``title`` with each path-like token (a slash in it, or a name with a file extension such as ``a.py`` or a
    dotted module) written as ``[path]``: the question must not name the answer."""
    out = []
    for word in title.split():
        core = word.strip(_EDGE)
        out.append(word.replace(core, "[path]") if core and _PATHLIKE.match(core) else word)
    return " ".join(out)


def generated(path: str) -> bool:
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch("/" + path, p) for p in GENERATED)


@dataclass(frozen=True)
class LiftTask:
    id: str  # plan#step
    title: str
    question: str
    base: str
    commits: tuple[str, ...]
    files: tuple[str, ...]  # the answer: changed files the base commit holds
    done_at: str = ""

    def graph_task(self, repo: str) -> Task:
        """The task as ``kg bench build`` takes it: a graph of ``repo`` at the base commit."""
        return Task(LIFT_SET, self.id, self.id, repo, self.base, "", self.question, self.files)

    def to_json(self) -> dict:
        return {**asdict(self), "commits": list(self.commits), "files": list(self.files)}

    @classmethod
    def from_json(cls, data: Mapping) -> LiftTask:
        return cls(**{**data, "commits": tuple(data["commits"]), "files": tuple(data["files"])})


def sample(tasks: list[LiftTask], size: int | None, seed: int) -> list[LiftTask]:
    """``size`` of ``tasks`` (all without one), ordered by the SHA-256 of the seed and their id: the same seed takes
    the same tasks, in the same order."""
    ordered = sorted(tasks, key=lambda t: hashlib.sha256(f"{seed}:{t.id}".encode()).hexdigest())
    return ordered if size is None else ordered[:size]


# -- scoring -------------------------------------------------------------------------------------------------------


def answered(text: str, root: str = "") -> list[str]:
    """The files an arm answered: the last ``{"files": [...]}`` of its text, each path relative to the repository
    (``root`` and a leading ``./`` taken off), each once, at most MAX_FILES."""
    found: list[str] = []
    for match in reversed(_FILES.findall(text or "")):
        try:
            files = json.loads(match).get("files")
        except ValueError:
            continue
        if isinstance(files, list):
            found = [f for f in files if isinstance(f, str)]
            break
    out: list[str] = []
    prefix = root.rstrip("/") + "/" if root else None
    for path in found:
        path = path.strip()
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :]
        while path.startswith("./"):
            path = path[2:]
        if path and path not in out:
            out.append(path)
    return out[:MAX_FILES]


def score(predicted: list[str], files: Iterable[str]) -> dict:
    gold = set(files)
    top = set(predicted[:K])
    hits = len(gold & set(predicted))
    return {
        PRIMARY: round(len(gold & top) / len(gold), 4) if gold else 0.0,
        f"recall@{MAX_FILES}": round(hits / len(gold), 4) if gold else 0.0,
        "precision": round(hits / len(predicted), 4) if predicted else 0.0,
        f"all_files@{K}": float(bool(gold) and gold <= top),
        "answered": len(predicted),
    }


@dataclass
class Session:
    """What one Claude Code session did, read from its stream-json lines (``read_stream``)."""

    text: str = ""
    tools: dict[str, int] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    cost: float = 0.0
    turns: int = 0
    stop: str | None = None  # the result's subtype: success, error_max_turns, error_max_budget_usd...
    error: str | None = None
    mcp: dict[str, str] = field(default_factory=dict)  # each MCP server's status as the session started


def read_stream(lines: Iterable[str]) -> Session:
    session = Session()
    texts: list[str] = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            for server in event.get("mcp_servers") or []:
                if isinstance(server, dict) and server.get("name"):
                    session.mcp[str(server["name"])] = str(server.get("status") or "")
        elif event.get("type") == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    name = str(block.get("name") or "")
                    session.tools[name] = session.tools.get(name, 0) + 1
                elif block.get("type") == "text":
                    texts.append(str(block.get("text") or ""))
        elif event.get("type") == "result":
            _read_result(session, event, texts)
    session.text = "\n".join(texts)
    return session


def _read_result(session: Session, event: dict, texts: list[str]) -> None:
    used = event.get("usage") or {}

    def number(key):
        value = used.get(key)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    session.usage = {
        "input": number("input_tokens"),
        "cache_read": number("cache_read_input_tokens"),
        "cache_write": number("cache_creation_input_tokens"),
        "output": number("output_tokens"),
    }
    cost = event.get("total_cost_usd")
    session.cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else 0.0
    session.turns = int(event.get("num_turns") or 0)
    session.stop = str(event.get("subtype") or "") or None
    if isinstance(event.get("result"), str):
        texts.append(event["result"])
    if event.get("is_error") and session.stop == "success":
        session.error = claude_code._masked(str(event.get("result") or "error"))


def tool_counts(tools: Mapping[str, int]) -> dict:
    kg = sum(n for name, n in tools.items() if name.startswith(f"mcp__{SERVER}__"))
    return {
        "total": sum(tools.values()),
        "grep_read": sum(n for name, n in tools.items() if name in ("Grep", "Read")),
        "kg": kg,
        "by_name": dict(sorted(tools.items())),
    }


# -- the arms ------------------------------------------------------------------------------------------------------


def argv(claude: str, arm: str, *, model: str, max_turns: int, budget: float, mcp: dict | None) -> list[str]:
    allowed = list(BARE_TOOLS) + ([f"mcp__{SERVER}"] if mcp else [])
    out = [
        claude,
        "-p",
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(max_turns),
        "--max-budget-usd",
        f"{budget:.2f}",
        "--tools",
        ",".join(BARE_TOOLS),
        "--allowedTools",
        ",".join(allowed),
        "--disallowedTools",
        ",".join(DENIED),
        "--strict-mcp-config",
        "--setting-sources",
        "project",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]
    if mcp:
        out += ["--mcp-config", json.dumps(mcp)]
    return out


def mcp_config(harness: Path, home: Path) -> dict:
    """The kg arm's one MCP server: this module over stdio, on the graph of ``harness`` in the kg home ``home``."""
    return {
        "mcpServers": {
            SERVER: {
                "command": sys.executable,
                # -I: the session's directory is a checkout of evo-agents at an older commit, never on sys.path
                "args": ["-I", "-m", __name__, str(harness)],
                "env": {"EVO_KG_HOME": str(home)},
            }
        }
    }


_SESSION_VARIABLES = ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_AGENT_SDK_VERSION")


def arm_env(env: Mapping[str, str]) -> dict[str, str]:
    """The environment of an arm's Claude Code: the login of this machine or run (``claude_code``), no API key, none of
    the variables of a Claude Code session this command may run in, and none of evo-agents' own (no hub to ask)."""
    out = {}
    for key, value in claude_code.with_run_login(env).items():
        if key in claude_code.KEY_VARIABLES or key in _SESSION_VARIABLES or key.startswith("EVO_"):
            continue
        if key.startswith("CLAUDE_CODE_") and key != claude_code.LOGIN_VARIABLE:
            continue
        out[key] = value
    return out


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        return Git(cwd, timeout=600, env={"LC_ALL": "C"}, chdir=True).out(*args)
    except GitFailed as exc:
        raise BenchError(f"git {' '.join(args[:2])} failed: {' '.join(exc.stderr.split())[-300:]}") from None
    except GitError as exc:
        raise BenchError(f"git {' '.join(args[:2])} failed: {exc}") from None


def workspace(path: Path, clone: Path, base: str) -> Path:
    """A repository at ``path`` that holds the history up to ``base`` and nothing after it, checked out at ``base``
    with no remote: fetched from ``clone`` by the commit's name, as a replay's arm is. Put back as it was (``reset``,
    ``clean``) when it exists."""
    if (path / ".git").is_dir():
        _git("reset", "-q", "--hard", base, cwd=path)
        _git("clean", "-q", "-fdx", cwd=path)
        return path
    path.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", cwd=path)
    _git("fetch", "-q", "--no-tags", str(clone), base, cwd=path)
    _git("checkout", "-q", "--detach", base, cwd=path)
    return path


Runner = Callable[..., "subprocess.Popen"]


def run_arm(
    task: LiftTask,
    arm: str,
    root: Path,
    *,
    model: str,
    max_turns: int,
    budget: float,
    mcp: dict | None,
    env: Mapping[str, str] | None = None,
    popen: Runner = subprocess.Popen,
) -> dict:
    """One arm on one task in the repository ``root``: the record of its run (see the module)."""
    env = os.environ if env is None else env
    claude = claude_code.binary(env)
    if claude is None:
        raise BenchError("claude is not installed on this machine (install Claude Code and run claude login)")
    prompt = PROMPT.format(max_files=MAX_FILES, question=task.question)
    start = time.monotonic()
    error = None
    lines: list[str] = []
    try:
        proc = popen(
            argv(claude, arm, model=model, max_turns=max_turns, budget=budget, mcp=mcp),
            cwd=root,
            env=arm_env(env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out, err = proc.communicate(prompt, timeout=CALL_TIMEOUT)
        lines = (out or "").splitlines()
        if proc.returncode != 0 and not any('"type":"result"' in line.replace(" ", "") for line in lines):
            error = claude_code._masked(f"claude exited {proc.returncode}: {err or out}")
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        lines = (out or "").splitlines()
        error = f"no result within {CALL_TIMEOUT}s"
    except OSError as exc:
        error = f"claude did not run: {type(exc).__name__}"
    seconds = round(time.monotonic() - start, 1)
    session = read_stream(lines)
    refused = claude_code._refusal(f"{error or ''} {session.error or ''}") if (error or session.error) else None
    if refused is not None:
        raise refused
    if mcp and session.mcp.get(SERVER) != "connected" and not error:
        error = f"the kg server did not connect: {session.mcp.get(SERVER) or 'not started'}"
    predicted = answered(session.text, str(root))
    tokens = sum(session.usage.values())
    return {
        "bench": LIFT_SET,
        "id": task.id,
        "part": PART,
        "repo": "",
        "language": "",
        "method": arm,
        "metrics": score(predicted, task.files),
        "answer": predicted,
        "tools": tool_counts(session.tools),
        "usage": session.usage,
        "cost_usd": round(session.cost, 6),
        "turns": session.turns,
        "seconds": seconds,
        "stop": session.stop,
        "mcp": session.mcp,
        "tokens": tokens,
        "ms": seconds * 1000,
        "error": error or session.error,
        "skipped": None,
    }


# -- memory --------------------------------------------------------------------------------------------------------


def _cgroup_dir() -> Path | None:
    try:
        line = Path("/proc/self/cgroup").read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        return None
    directory = Path("/sys/fs/cgroup") / line.partition("::")[2].lstrip("/")
    return directory if line.startswith("0::") and (directory / "memory.stat").is_file() else None


def cgroup_anon() -> int | None:
    """The anonymous memory of this process's cgroup in bytes (``anon`` of ``memory.stat``): what it holds less the
    page cache the kernel gives back on demand. None without cgroup v2."""
    directory = _cgroup_dir()
    if directory is None:
        return None
    try:
        for line in (directory / "memory.stat").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(" ")
            if key == "anon" and value.strip().isdigit():
                return int(value)
    except OSError:
        return None
    return None


class Sampler:
    """The most ``read`` gave while the ``with`` block ran, sampled every SAMPLE_SECONDS, in MB (None: nothing read)."""

    def __init__(self, read: Callable[[], int | None] = cgroup_anon, every: float = SAMPLE_SECONDS):
        self.read, self.every = read, every
        self.peak: int | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self) -> None:
        value = self.read()
        if value is not None and (self.peak is None or value > self.peak):
            self.peak = value

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            self._sample()

    def __enter__(self) -> Sampler:
        self._sample()
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop.set()
        self._thread.join()
        self._sample()

    @property
    def mb(self) -> int | None:
        return None if self.peak is None else round(self.peak / (1 << 20))


def build_apart(lay: graphs.Layout, task: Task, git_url: str) -> tuple[graphs.Built, int | None]:
    """``graphs.build_graph`` in a process of its own, and the most memory that process held (MB): the graph's
    memory goes back to the system as the process ends."""
    spec = json.dumps({"cache": str(lay.cache), "task": asdict(task), "git_url": git_url})
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-m", __name__, "build", spec],
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return graphs.Built(task, False, BUILD_TIMEOUT, f"build took over {BUILD_TIMEOUT}s"), None
    lines = done.stdout.strip().splitlines()
    try:
        out = json.loads(lines[-1]) if lines else {}
    except ValueError:
        out = {}
    if done.returncode != 0 or not isinstance(out, dict) or "reused" not in out:
        why = " ".join((done.stderr or done.stdout).split())[-300:] or f"exit {done.returncode}"
        return graphs.Built(task, False, 0.0, f"build process failed: {why}"), None
    built = graphs.Built(task, bool(out["reused"]), float(out.get("seconds") or 0.0), out.get("error"))
    return built, out.get("max_rss_mb")


def _build_main(spec: str) -> int:
    import resource

    data = json.loads(spec)
    task = Task(**{**data["task"], "files": tuple(data["task"]["files"])})
    built = graphs.build_graph(graphs.layout(Path(data["cache"])), task, git_url=data["git_url"], room=Options().room)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KB on Linux
    print(
        json.dumps({"reused": built.reused, "seconds": built.seconds, "error": built.error, "max_rss_mb": rss // 1024})
    )
    return 0


# -- the budget ----------------------------------------------------------------------------------------------------


class Budget:
    """The hard stop: what was spent, what the calls in flight may spend, and the share a new call gets."""

    def __init__(self, cost_max: float, spent: float = 0.0, call_max: float = CALL_MAX_USD):
        self.cost_max = cost_max
        self.spent = spent
        self.call_max = call_max
        self.held = 0.0
        self._lock = threading.Lock()

    def take(self) -> float | None:
        """The share of a call that starts now, held until ``settle``; None when less than MIN_CALL_USD is left."""
        with self._lock:
            left = self.cost_max - self.spent - self.held
            if left < MIN_CALL_USD:
                return None
            share = min(self.call_max, left)
            self.held += share
            return share

    def settle(self, share: float, cost: float) -> None:
        with self._lock:
            self.held -= share
            self.spent += cost


# -- a run ---------------------------------------------------------------------------------------------------------


@dataclass
class Options:
    repo: str = "evo-agents"  # the repo of the tasks, as the bench names its clone
    checkout: Path | None = None  # where the bench clones it from
    model: str = MODEL
    max_turns: int = MAX_TURNS
    arms: tuple[str, ...] = ARMS
    rerun: int = 0
    cost_max: float = 25.0
    call_max: float = CALL_MAX_USD
    jobs: int = 1
    seed: int = 0
    since: str = ""
    room: graphs.Room = field(default_factory=lambda: graphs.Room(cap_gb=20.0, reserve_gb=8.0))
    progress: Callable[[str], None] | None = None
    builder: Callable[[graphs.Layout, Task], tuple[graphs.Built, int | None]] | None = None  # build_apart by default


@dataclass
class Outcome:
    records: list[dict]
    stopped: str | None  # why the run stopped before running every arm of every task
    spent: float


def usable(row: dict) -> bool:
    """A result to keep: the arm ran without error, and a kg arm had its server (a kg arm without it is a bare arm)."""
    if row.get("error"):
        return False
    return row.get("method") != KG or (row.get("mcp") or {}).get(SERVER) == "connected"


def read_results(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("bench") == LIFT_SET:
            out.append(row)
    return out


class _Results:
    """``work``/results.jsonl as a run appends to it from its threads, and the records of it that are results."""

    def __init__(self, path: Path, records: list[dict]):
        self.path, self.records, self.lock = path, records, threading.Lock()

    def keep(self, row: dict) -> None:
        with self.lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if usable(row):
                self.records.append(row)


def _run_arm(
    task: LiftTask,
    arm: str,
    root: Path,
    clone: Path,
    mcp: dict | None,
    build_mb: int | None,
    *,
    options: Options,
    budget: Budget,
    results: _Results,
    arm_runner: Callable[..., dict],
) -> bool:
    """Run ``arm`` on ``task`` in a workspace at ``root`` with a share of ``budget`` and keep its row; False when the
    budget has no share left."""
    say = options.progress or (lambda line: None)
    share = budget.take()
    if share is None:
        return False
    cost = 0.0
    try:
        workspace(root, clone, task.base)
        with Sampler() as sampler:
            row = arm_runner(task, arm, root, model=options.model, max_turns=options.max_turns, budget=share, mcp=mcp)
        cost = row.get("cost_usd") or 0.0
    finally:
        budget.settle(share, cost)
    row["memory"] = {"build_mb": build_mb, "cgroup_anon_mb": sampler.mb}
    results.keep(row)
    m = row["metrics"]
    say(
        f"{task.id} {arm}: {PRIMARY} {m[PRIMARY]} precision {m['precision']} tools {row['tools']['total']} "
        f"${cost:.3f} (spent {budget.spent:.2f}) memory {row['memory']}"
        f"{' error: ' + row['error'] if row.get('error') else ''}"
    )
    return True


def run_lift(
    tasks: list[LiftTask], work: Path, options: Options, *, arm_runner: Callable[..., dict] = run_arm
) -> Outcome:
    """Run every arm of ``options`` on ``tasks`` (and the bare arm again on the first ``rerun`` of them) within the
    budget, keeping each result in ``work``/results.jsonl as it ends (see the module)."""
    say = options.progress or (lambda line: None)
    work.mkdir(parents=True, exist_ok=True)
    ids = {t.id for t in tasks}
    kept = [
        r for r in read_results(work / "results.jsonl") if r.get("id") in ids
    ]  # a smaller sample reads only its own
    done = {(r["id"], r["method"]) for r in kept if usable(r)}
    # the last record of each task and arm that ran without error: a failed try left before it is not a result
    results = _Results(work / "results.jsonl", list({(r["id"], r["method"]): r for r in kept if usable(r)}.values()))
    budget = Budget(options.cost_max, sum(r.get("cost_usd") or 0.0 for r in kept), options.call_max)
    lay = graphs.layout(work / "cache")
    graph_lock = threading.Lock()
    stopped: list[str] = []
    wanted = {t.id: [a for a in options.arms] + ([RERUN] if i < options.rerun else []) for i, t in enumerate(tasks)}

    def build(lay: graphs.Layout, gtask: Task) -> tuple[graphs.Built, int | None]:
        return build_apart(lay, gtask, str(options.checkout or ""))

    builder = options.builder or build

    def one(task: LiftTask) -> None:
        arms = [a for a in wanted[task.id] if (task.id, a) not in done]
        if not arms or stopped:
            return
        gtask = task.graph_task(options.repo)
        root = work / "ws" / graphs.slug(task.id)
        try:
            with graph_lock:
                clone = graphs.ensure_commit(lay, gtask, str(options.checkout or ""))
            for arm in arms:
                if stopped:
                    return
                mcp, build_mb = None, None
                if arm == KG:
                    with graph_lock:
                        built, build_mb = builder(lay, gtask)
                    if built.error:
                        say(f"{task.id} {arm}: graph failed: {built.error}")
                        results.keep(
                            {**_failed(task, arm), "error": f"graph: {built.error}", "memory": {"build_mb": build_mb}}
                        )
                        continue
                    mcp = mcp_config(lay.harness(gtask), lay.home)
                ran = _run_arm(
                    task,
                    arm,
                    root,
                    clone,
                    mcp,
                    build_mb,
                    options=options,
                    budget=budget,
                    results=results,
                    arm_runner=arm_runner,
                )
                if not ran:
                    stopped.append(f"budget: {budget.spent:.2f} of {budget.cost_max:g} USD spent")
                    return
        except claude_code.ClaudeStop as stop:
            stopped.append(f"{stop.kind}: {stop}")
        except BenchError as exc:
            say(f"{task.id}: {exc}")
            results.keep({**_failed(task, wanted[task.id][0]), "error": str(exc)[:300]})
        finally:
            with graph_lock:
                graphs.prune_graph(lay, gtask)
            shutil.rmtree(root, ignore_errors=True)

    with ThreadPoolExecutor(max_workers=max(1, options.jobs)) as pool:
        futures: list[Future] = [pool.submit(one, t) for t in tasks]
        for f in futures:
            f.result()
    return Outcome(results.records, stopped[0] if stopped else None, round(budget.spent, 4))


def _failed(task: LiftTask, arm: str) -> dict:
    return {"bench": LIFT_SET, "id": task.id, "part": PART, "method": arm, "cost_usd": 0.0, "skipped": None}


# -- the summary ---------------------------------------------------------------------------------------------------


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def arm_numbers(records: list[dict]) -> dict:
    """An arm's means over its tasks: the metrics, tool calls, tokens, cost, turns and time."""
    metrics = sorted({k for r in records for k in r["metrics"]})
    return {
        "n": len(records),
        "primary": _mean(r["metrics"].get(PRIMARY) for r in records),
        "precision": _mean(r["metrics"].get("precision") for r in records),
        "metrics": {k: _mean(r["metrics"].get(k) for r in records) for k in metrics},
        "tools": {k: _mean(r["tools"][k] for r in records) for k in ("total", "grep_read", "kg")},
        "usage": {
            k: _mean(r["usage"].get(k, 0) for r in records) for k in ("input", "cache_read", "cache_write", "output")
        },
        "mean_tokens": _mean(r["tokens"] for r in records),
        "cost_usd": _mean(r["cost_usd"] for r in records),
        "turns": _mean(r["turns"] for r in records),
        "seconds": _mean(r["seconds"] for r in records),
        "p95_ms": None,
        "memory_peak_mb": {
            k: max((m for r in records if (m := (r.get("memory") or {}).get(k)) is not None), default=None)
            for k in ("build_mb", "cgroup_anon_mb")
        },
        "stops": {
            s: sum(1 for r in records if r.get("stop") == s) for s in sorted({str(r.get("stop")) for r in records})
        },
    }


def summary(tasks: list[LiftTask], outcome: Outcome, options: Options) -> dict:
    """The bench summary of a lift run (see the module)."""
    by_arm: dict[str, list[dict]] = {}
    for r in outcome.records:
        by_arm.setdefault(r["method"], []).append(r)
    arms = [a for a in (*ARMS, RERUN) if a in by_arm]
    costs: dict[str, float] = {}
    for r in outcome.records:
        if r["method"] in ARMS:
            costs[r["id"]] = costs.get(r["id"], 0.0) + (r.get("cost_usd") or 0.0)
    paired = [i for i in costs if all((i, a) in {(r["id"], r["method"]) for r in outcome.records} for a in ARMS)]
    numbers = {a: arm_numbers(by_arm[a]) for a in arms}
    primary_arm = KG if KG in numbers else (arms[0] if arms else KG)
    return {
        "format": FORMAT,
        "created_at": utc_now(),
        "evo_ak": {"version": __version__, "sha": evo_ak_sha()},
        "extractor": graphs.extractor(),
        "split": PART,
        "arms": arms,
        "settings": {
            "model": options.model,
            "max_turns": options.max_turns,
            "max_files": MAX_FILES,
            "k": K,
            "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
            "arms": list(options.arms),
            "rerun": options.rerun,
            "since": options.since,
            "repo": options.repo,
            "seed": options.seed,
            "tasks": len(tasks),
            "cost_max": options.cost_max,
            "jobs": options.jobs,
            "search": "graph",
            "parts": [PART],
        },
        "cost": {
            "usd": round(outcome.spent, 4),  # every call, those that failed included
            "model_calls": len(outcome.records),
            "per_pair_usd": round(sum(costs[i] for i in paired) / len(paired), 4) if paired else None,
            "pairs": {i: round(costs[i], 4) for i in sorted(paired)},
        },
        "stopped": outcome.stopped,
        "benches": {
            LIFT_SET: {
                "primary": PRIMARY,
                "method": primary_arm,
                "arms": numbers,
                "parts": {PART: numbers.get(primary_arm, {"n": 0})},
            }
        },
        "task_set": [t.to_json() for t in tasks],
        "tasks": sorted(outcome.records, key=lambda r: (r["id"], r["method"])),
    }


# -- the kg arm's MCP server ---------------------------------------------------------------------------------------


def serve(harness: str) -> int:
    """The MCP server over stdio of the kg arm: the kg_* tools on the bench graph of ``harness`` in $EVO_KG_HOME."""
    from evo_agents.kg.bench.run import session_of
    from evo_agents.kg.project import load_project_at
    from evo_agents.kg.serve.core import serve_stdio

    project = load_project_at(Path(harness), Path(os.environ["EVO_KG_HOME"]))
    return serve_stdio(session_of(project, "graph"))


if __name__ == "__main__":
    raise SystemExit(_build_main(sys.argv[2]) if sys.argv[1] == "build" else serve(sys.argv[1]))
