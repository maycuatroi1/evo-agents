"""The worker's PreToolUse hook of waits: what the agent of a claude-code plan or chat run may not use to wait.

A plan or chat run waits for a time or an event with ``evo-agents worker wait`` (``evo_agents.hub.server.runs.routes.run_waits``): its turn
ends, the hub parks the run at once when the wait wakes later than ``runs.DECISION_WAIT_SECONDS``, the run holds no
worker slot, and the session goes on, on the same worker, when the wait wakes. A wait inside the session parks
nothing: the adapter keeps the session open while a command the agent started in the background runs, up to the run's
time cap (``runtimes.claude_code``), and a foreground ``sleep`` holds the turn. Run #1537 of evo-agents (2026-11-04)
held a slot of worker #23 for more than seven hours, four to five of them waiting for the CI of a tag, PyPI, builds of
the knowledge graph on the hub and kg_init runs, with Monitor watches, loops that slept and a ``sleep 590``, and the
worker could not self-update while it was held.

``WaitGuard`` refuses, in a run of a kind the hub takes a wait of (``runner.traits.Kind.waits``: plan and chat):

- the Monitor tool, a watch of a command's output, whatever it watches;
- a Bash command, in the foreground or the background, that sleeps SLEEP_LIMIT seconds or more at once, holds a loop
  (``while``, ``until``, ``for``) that sleeps LOOP_SLEEP seconds or more, or runs a command that blocks until something
  elsewhere ends (WATCHERS: ``gh run watch``, ``gh pr checks --watch``, ``watch``, ``evo-agents hub run logs --follow``,
  ``evo-agents hub run watch``).

It refuses too, through ``evo_agents.worker.guards.test_runs``, a Bash command that runs a broad test selection (the whole
suite, a directory, more than ``guards.test_runs.MAX_FILES`` files, or a ``timeout`` over ``guards.test_runs.MAX_SECONDS``), and
through ``evo_agents.worker.guards.workspace_checks`` one that runs the checks of every package of a JavaScript workspace
(``pnpm check`` of a root whose script runs ``turbo run typecheck``, ``turbo run`` or ``pnpm -r`` without a filter),
read from the directory the hook says the session is in. Both read the command less the bodies of its heredocs.

The refusal tells the agent to wait with ``evo-agents worker wait`` and end its turn. Work on the machine (tests, a
build) still runs in the background as before. The thresholds are a reading of the commands such waits use, not a
boundary: a poll kept in a script, or a sleep under another name, gets past the hook, so the plan run's prompt
(``run_prompts.WAIT_RULE``), the chat run's (``chat_runs.WAIT_RULE``) and the execute-plan skill say the same.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from evo_agents.worker.guards import test_runs as broad_tests
from evo_agents.worker.guards import workspace_checks as broad_checks
from evo_agents.worker.guards.command_classes import SHELLS, shell_script, simple_commands, without_heredocs
from evo_agents.worker.runner import traits as run_kinds

SLEEP_LIMIT = 120  # seconds one sleep may last before it is a wait
LOOP_SLEEP = 5  # seconds a sleep inside a loop may last before the loop is a poll
LOOPS = frozenset({"while", "until", "for"})
KEYWORDS = frozenset({"do", "then", "else", "elif", "{", "!", "time"})  # words before a command of a compound one
WRAPPERS = frozenset({"timeout", "gtimeout", "nohup", "setsid", "stdbuf"})
DURATION = re.compile(r"^(\d+(?:\.\d+)?)([smhd]?)$")
UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
EVO_PROGRAMS = frozenset({"evo-agents", "evo-ak"})
MAX_WHAT = 160
REFUSAL = (
    "This run would wait inside its session ({what}). A wait there holds the worker's slot for as long as it "
    "lasts, and the run cannot park while the session waits. Wait with `evo-agents worker wait --reason TEXT --until "
    "+15m` instead (and --step KEY when the run has a plan) (--on and --contains wake it sooner on an event of the hub, such as another plan's step "
    "done), then end your turn: the hub parks the run, which holds no worker, and wakes this session on the same "
    "worker when the time comes. Then look once, and wait again if it has not come. A GitHub Actions run (the CI of "
    "a tag, a deploy) wakes it sooner, as soon as a job fails or it completes, with --on github.workflow_run "
    "--contains repo=OWNER/NAME --contains run_id=ID, and a pull request when its checks finish or it conflicts, "
    "merges or closes, with --on github.pull_request --contains repo=OWNER/NAME --contains number=N. Work on this machine, such as "
    "tests or a build, may run in the background; waiting for something elsewhere (the CI of a commit, a pull request "
    "or a tag, a package on an index, a build or a run on the hub, a deploy) may not."
)


def _what(words: list[str]) -> str:
    text = " ".join(words)
    return text if len(text) <= MAX_WHAT else text[: MAX_WHAT - 3] + "..."


def _seconds(words: list[str]) -> float:
    """The seconds ``sleep`` sleeps for its arguments ``words`` (GNU sleep adds them up); 0 for one it cannot read."""
    total = 0.0
    for word in words:
        found = DURATION.match(word)
        if found is None:
            break
        total += float(found.group(1)) * UNIT_SECONDS[found.group(2)]
    return total


def _bare(words: list[str]) -> list[str]:
    """``words`` from the command on: the keywords of a compound command and the wrappers (with their options and a
    duration of ``timeout``) left out."""
    index = 0
    while index < len(words):
        name = PurePosixPath(words[index]).name
        if words[index] in KEYWORDS:
            index += 1
        elif name in WRAPPERS:
            index += 1
            while index < len(words) and (words[index].startswith("-") or DURATION.match(words[index])):
                index += 1
        else:
            break
    return words[index:]


def _watcher(words: list[str]) -> bool:
    """Whether the command ``words`` blocks until something elsewhere ends (the module's WATCHERS)."""
    name = PurePosixPath(words[0]).name
    rest = words[1:]
    if name == "watch":
        return True
    if name == "gh":
        if rest[:2] == ["run", "watch"]:
            return True
        return rest[:2] == ["pr", "checks"] and "--watch" in rest
    if name in EVO_PROGRAMS:
        if rest[:3] == ["hub", "run", "watch"]:
            return True
        return rest[:3] == ["hub", "run", "logs"] and any(word in ("-f", "--follow") for word in rest[3:])
    return False


def waiting(command: str, depth: int = 0) -> str | None:
    """What in the Bash ``command`` is a wait (the module's rules), as words of it; None when nothing is."""
    looped = False
    loop_sleep: list[str] | None = None
    for words in simple_commands(command):
        words = _bare(words)
        if not words:
            continue
        name = PurePosixPath(words[0]).name
        if name in SHELLS and depth < 3:
            script = shell_script(words)
            found = waiting(script, depth + 1) if script else None
            if found:
                return found
            continue
        if name in LOOPS:
            looped = True
        if _watcher(words):
            return _what(words)
        if name == "sleep":
            seconds = _seconds(words[1:])
            if seconds >= SLEEP_LIMIT:
                return _what(words)
            if seconds >= LOOP_SLEEP and loop_sleep is None:
                loop_sleep = words
    if looped and loop_sleep is not None:
        return f"a loop that runs {_what(loop_sleep)}"
    return None


@dataclass
class WaitGuard:
    """The hook of waits of one plan or chat run (module docstring), and how it records a refusal (``record``, a text and a
    body)."""

    record: Callable[[str, dict], None] = field(default=lambda text, body: None)
    run_id: int | None = None

    def refused(self, tool_name: str, tool_input) -> str | None:
        """What the call of ``tool_name`` waits on, when it is a wait the run may not make; None otherwise."""
        given = tool_input if isinstance(tool_input, Mapping) else {}
        if tool_name == "Monitor":
            command = given.get("command")
            return "a Monitor watch" + (f" of {_what([command])}" if isinstance(command, str) and command else "")
        if tool_name == "Bash" and isinstance(given.get("command"), str):
            return waiting(given["command"])
        return None

    def too_broad(self, tool_name: str, tool_input, cwd=None) -> tuple[str, str, str] | None:
        """What in the call of ``tool_name``, made from directory ``cwd``, is a broad test run (``guards.test_runs.broad``)
        or a check of a whole JavaScript workspace (``guards.workspace_checks.whole_workspace``): its rule, what it is and the
        refusal's text; None otherwise."""
        given = tool_input if isinstance(tool_input, Mapping) else {}
        if tool_name != "Bash" or not isinstance(given.get("command"), str):
            return None
        command = without_heredocs(given["command"])
        found = broad_tests.broad(command)
        if found is not None:
            return "tests", found, broad_tests.REFUSAL.format(what=found)
        found = broad_checks.whole_workspace(command, cwd if isinstance(cwd, str) and cwd else None)
        if found is not None:
            return "workspace", found, broad_checks.REFUSAL.format(what=found)
        return None

    def check(self, tool_name: str, tool_input, cwd=None) -> str | None:
        """Why the call is refused, recorded as an event of the run; None when it goes through. ``cwd`` is the
        directory the session is in, as the hook says it. A command the guard cannot read goes through: the guard is
        a second layer, not the boundary."""
        try:
            what = self.refused(tool_name, tool_input)
            broad = self.too_broad(tool_name, tool_input, cwd) if what is None else None
        except Exception:
            return None
        if broad is not None:
            rule, found, refusal = broad
            kind = "a broad test selection" if rule == "tests" else "the checks of every package of a workspace"
            self.record(
                f"Refused {tool_name}: the run would run {kind} ({found})",
                {"tool": tool_name, "what": found, "verdict": "refused", "run": self.run_id, "rule": rule},
            )
            return refusal
        if what is None:
            return None
        self.record(
            f"Refused {tool_name}: the run would wait in its session ({what})",
            {"tool": tool_name, "what": what, "verdict": "refused", "run": self.run_id},
        )
        return REFUSAL.format(what=what)


def claude_wait_hook(guard: WaitGuard | None):
    """The PreToolUse callback of the Claude Agent SDK for ``guard``, or None without one."""
    if guard is None:
        return None

    async def wait_guard(data, tool_use_id, context) -> dict:
        why = guard.check(str(data.get("tool_name") or ""), data.get("tool_input"), data.get("cwd"))
        if why is None:
            return {}
        decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}
        return {"hookSpecificOutput": decision}

    return wait_guard


def for_run(run) -> WaitGuard | None:
    """The hook of waits of a run of the daemon (``runner.context.Run``): a plan or chat run's, None for any other kind."""
    if not run_kinds.of(run.spec.get("kind")).waits:
        return None
    return WaitGuard(record=lambda text, body: run.note(text, wait=body), run_id=run.id)
