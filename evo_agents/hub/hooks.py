"""evo-agents hub hook session-start|stop|post-tool-use: the Claude Code hooks of the evo-hub plugin, which sync
memories, digests and the plan copies of the session's directory (docs/hub.md). A hook never fails the session."""

from __future__ import annotations

import _thread
import contextlib
import json
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from evo_agents.hub.api.project import Digests
from evo_agents.hub.client import (
    FILE_MODE,
    Hub,
    HubError,
    NotSignedIn,
    Unreachable,
    hub_dir,
    load_credentials,
    look_from,
    transient,
)
from evo_agents.hub.sessions import digest
from evo_agents.infra.files import JsonFile, write_atomic

REQUEST_TIMEOUT = 5.0
# Seconds for a whole run; hooks.json gives Claude Code's limit. SessionEnd holds the session's exit while it runs.
BUDGETS = {"session-start": 20.0, "stop": 15.0, "session-end": 12.0}
LOCK_WAIT = 5.0
COOLDOWN = 120.0
STATE_FILE = "hook-state.json"
STATE_VERSION = 1
MAX_PAYLOAD = 1 << 20
MAX_LINE = 600
LOGIN_HINT = "`evo-agents hub login --url URL` signs in"
PULLED = ("pulled", "updated", "restored")
RUN_VARIABLE = "EVO_RUN_ID"
DIGEST_BACKLOG = 3
REFUSAL_COOLDOWN = 600.0
SWEEP_READS = 40
SWEEP_SECONDS = 2.0
SWEEP_SETTLE_SECONDS = 600.0
SWEEP_MARGIN_SECONDS = 3.0
WORKER_HOME_VARIABLE = "EVO_WORKER_HOME"


class OutOfTime(BaseException):
    pass


@contextlib.contextmanager
def budget(seconds: float):
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def expire(signum, frame):
        raise OutOfTime

    if not hasattr(signal, "setitimer"):
        previous = signal.signal(signal.SIGINT, expire)
        timer = threading.Timer(seconds, _thread.interrupt_main)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            signal.signal(signal.SIGINT, previous)
        return
    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def read_payload(stream=None, limit: int = MAX_PAYLOAD) -> dict:
    stream = sys.stdin if stream is None else stream
    try:
        if stream is None or stream.isatty():
            return {}
        data = json.loads(stream.read(limit) or "{}")
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def session_dir(payload: dict) -> Path:
    for value in (os.environ.get("CLAUDE_PROJECT_DIR"), payload.get("cwd")):
        if isinstance(value, str) and value and os.path.isabs(value):
            return Path(value)
    return Path.cwd()


def _now() -> float:
    return time.time()


def worker_run() -> int | None:
    value = os.environ.get(RUN_VARIABLE, "").strip()
    return int(value) if value.isascii() and value.isdigit() else None


def run_note(run_id: int) -> str:
    return (
        f"run #{run_id} on an evo-agents worker: no plan copy exported (the worker commits what the run leaves, and a "
        "run's commits hold only its own work) and no memory pushed at Stop (nobody reviews this unattended session), "
        "nor a session digest (the run's trace is on the hub)"
    )


def one_line(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_LINE else text[: MAX_LINE - 3] + "..."


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


class HookState:
    def __init__(self, directory: Path):
        self.path = directory / STATE_FILE

    def _read(self) -> dict:
        data = JsonFile(self.path).read()
        if data is None:
            return {}
        down = data.get("down") if isinstance(data, dict) and data.get("version") == STATE_VERSION else None
        return {url: at for url, at in (down or {}).items() if isinstance(at, (int, float))}

    def _write(self, down: dict) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            text = json.dumps({"version": STATE_VERSION, "down": down}, indent=2, sort_keys=True) + "\n"
            write_atomic(self.path, text.encode(), FILE_MODE)

    def down_since(self, url: str, now: float, cooldown: float | None = None) -> float | None:
        at = self._read().get(url)
        limit = COOLDOWN if cooldown is None else cooldown
        return at if at is not None and 0 <= now - at < limit else None

    def mark_down(self, url: str, now: float) -> None:
        down = self._read()
        down[url] = now
        self._write(down)

    def mark_up(self, url: str) -> None:
        down = self._read()
        if down.pop(url, None) is not None:
            self._write(down)


@dataclass
class Line:
    hub: str | None = None
    project: str | None = None
    parts: list[str] = field(default_factory=list)
    trouble: bool = False
    rules: str = ""
    waiting: str = ""

    def add(self, part: str, trouble: bool = False) -> None:
        self.parts.append(part)
        self.trouble = self.trouble or trouble

    def text(self) -> str:
        head = "evo-hub" + (f" {self.hub}" if self.hub else "")
        if self.hub:
            head += f", project {self.project}" if self.project else ", no hub project here (personal memories)"
        return one_line(f"{head}: {'; '.join(self.parts)}." if self.parts else f"{head}.")

    def context(self) -> str:
        return "\n\n".join(part for part in (self.text(), self.rules, self.waiting) if part)


def _ends_the_run(exc: BaseException) -> bool:
    return isinstance(exc, Unreachable) or (isinstance(exc, HubError) and exc.status == 401)


def failure(what: str, exc: BaseException) -> str:
    reason = str(exc) if isinstance(exc, HubError) else f"unexpected {type(exc).__name__}"
    return f"{what}: {reason}"


def _memory_place(sync, where: Path) -> str | None:
    try:
        place = sync.places.candidates(sync.target(where))[0]
    except (AttributeError, HubError):
        return None
    return place.project if place.scope == "project" else None


def _pull_memories(hub: Hub, login: str, where: Path, line: Line):
    from evo_agents.hub.memory.core import MemorySync

    sync = MemorySync(hub, login, prune=True, keep_changed=True, lock_timeout=LOCK_WAIT)
    try:
        report = sync.pull(where)
    except Exception as exc:
        if _ends_the_run(exc):
            raise
        line.project = line.project or _memory_place(sync, where)
        line.add(failure("memories not pulled", exc), trouble=True)
        return sync
    line.project = line.project or _memory_place(sync, where)
    pulled = sum(report.counts.get(key, 0) for key in PULLED)
    line.add(f"{_plural(pulled, 'memory', 'memories')} pulled")
    if report.counts.get("deleted"):
        line.add(f"{_plural(report.counts['deleted'], 'memory', 'memories')} the hub deleted removed here")
    if report.conflicts:
        line.add(
            f"{_plural(len(report.conflicts), 'memory conflict')}: the hub's version is kept under the name and this "
            "machine's next to it as a .conflict- copy, to merge and delete",
            trouble=True,
        )
    if report.errors:
        line.add(
            f"{_plural(len(report.errors), 'memory problem')} (`evo-agents hub memory pull` names them)",
            trouble=True,
        )
    return sync


def _harness(where: Path, line: Line) -> tuple[Path, str] | None:
    from evo_agents.harness import find_manifest, hub_project, load_manifest

    try:
        root = find_manifest(where)
        project = hub_project(load_manifest(root)) if root is not None else None
    except Exception as exc:
        line.add(failure("plans not exported, harness.yaml cannot be read", exc), trouble=True)
        return None
    if project is None:
        return None
    line.project = project
    return root, project


def _export_plans(hub: Hub, root: Path, project: str, line: Line) -> None:
    from evo_agents.hub.mirror import export

    try:
        result = export(hub, root, project, keep_edited=True)
    except Exception as exc:
        if _ends_the_run(exc):
            raise
        line.add(failure("plans not exported", exc), trouble=True)
        return
    written = sum(1 for p in result.plans if p["status"] == "written")
    kept = sum(1 for p in result.plans if p["status"] == "kept")
    done = [f"{_plural(written, 'plan copy', 'plan copies')} written"]
    if result.removed:
        done.append(f"{len(result.removed)} removed")
    line.add(", ".join(done) + f" of {_plural(len(result.plans), 'plan')} (no commit)")
    if kept:
        line.add(
            f"{_plural(kept, 'plan file')} edited outside the hub, left as {'it is' if kept == 1 else 'they are'} "
            "(`evo-agents harness validate` says how to push or restore them); mark steps with plan_step, never by "
            "editing plans/",
            trouble=True,
        )


def _check_skills(hub: Hub, line: Line) -> None:
    from evo_agents.hub.skill_sync import sync

    try:
        report = sync(hub, check=True)
    except Exception as exc:
        if _ends_the_run(exc):
            raise
        line.add(failure("skills not checked", exc), trouble=True)
        return
    if report.errors:
        line.add(f"skills: {_plural(len(report.errors), 'error')} (`evo-agents hub skills sync --check` says why)")
    elif report.differences:
        line.add(f"{_plural(report.differences, 'skill')} to sync (`evo-agents hub skills sync`)")
    else:
        line.add("skills up to date")


RULES_INTRO = (
    "Rules people set after correcting agents: follow each one. Personal ones are yours in every project, the "
    "project's apply to all of its work. `evo-agents hub rule show R-<n>` shows one."
)


WAITING_NOTE = (
    "To wait on a hub run from this session, start `evo-agents hub run watch RUN` in the background "
    "(run_in_background: true): it exits when the run, a decision of the project or a plan step changes. "
    "`evo-agents hub run logs RUN --follow` shows its live log until it ends. Do not poll with sleep."
)


def _load_rules(hub: Hub, project: str | None, line: Line) -> None:
    from evo_agents.hub import rules
    from evo_agents.hub.api.routes import query_string

    def active(project: str | None) -> list:
        found = hub.call("GET", "/v1/rules" + query_string({"status": rules.ACTIVE, "project": project}))
        return [rule for rule in found or [] if rule.get("scope") in (rules.PERSONAL, rules.PROJECT)]

    try:
        try:
            found = active(project)
        except HubError as exc:
            if project is None or exc.status != 404:
                raise
            found = active(None)
    except Exception as exc:
        if _ends_the_run(exc):
            raise
        line.add(failure("rules not loaded", exc), trouble=True)
        return
    text, taken, cut = rules.block(RULES_INTRO, rules.ordered(found))
    line.rules = text
    if taken:
        line.add(f"{_plural(len(taken), 'rule')} loaded" + (f", {len(cut)} cut for room" if cut else ""))


def session_start(payload: dict, line: Line) -> None:
    started = time.monotonic()
    run_id = worker_run()
    if run_id is not None:
        line.add(run_note(run_id))
    look_from(session_dir(payload))
    try:
        credentials = load_credentials()
    except NotSignedIn:
        line.add(f"not signed in to a hub, so nothing was synced; {LOGIN_HINT}")
        return
    except HubError as exc:
        line.add(str(exc), trouble=True)
        return
    if run_id is None:
        _start_transcripts()
    hub = Hub(credentials.url, credentials.token, timeout=REQUEST_TIMEOUT)
    line.hub = hub.url
    where = session_dir(payload)
    harness = _harness(where, line)
    state = HookState(hub_dir())
    try:
        sync = _pull_memories(hub, credentials.login, where, line)
        if harness is not None and run_id is None:
            _export_plans(hub, *harness, line)
        _check_skills(hub, line)
        if run_id is None:  # a run's agent is guarded by its worker's git hooks and gh shim
            from evo_agents.hub.guard import hook as guard_hook

            trouble = guard_hook.take(hub)
            if trouble:
                line.add(trouble, trouble=True)
        if run_id is None:
            _load_rules(hub, line.project, line)
    except HubError as exc:
        if not transient(exc):
            line.add(
                f"the hub refused this machine's token ({exc}), so nothing more was synced; {LOGIN_HINT}", trouble=True
            )
            return
        state.mark_down(hub.url, _now())
        line.add(
            f"the hub did not answer ({exc}), so the rest was not synced; memory files stay here and a later Stop "
            "pushes them",
            trouble=True,
        )
        return
    state.mark_up(hub.url)
    if run_id is None and line.project:
        line.waiting = WAITING_NOTE
    places = getattr(sync, "places", None)
    deadline = min(time.monotonic() + SWEEP_SECONDS, started + BUDGETS["session-start"] - SWEEP_MARGIN_SECONDS)
    if run_id is None and places is not None:
        _sweep_digests(hub.url, places, payload.get("session_id"), line, _now(), deadline)


def worker_worktrees(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get(WORKER_HOME_VARIABLE) or "~/.evo/worker").expanduser() / "worktrees"


def _entries(directory: Path) -> list:
    try:
        return sorted(os.scandir(directory), key=lambda entry: entry.name)
    except OSError:
        return []


def _unpushed(places, known: dict, swept: dict, skip, since: float, settled: float) -> list[tuple]:
    from evo_agents.hub.memory.places import SLUG, slug
    from evo_agents.hub.sessions.transcripts import claude_roots

    runs = slug(worker_worktrees())
    found, taken = [], set()
    for root in claude_roots():
        for folder in _entries(root):
            name = folder.name
            if not SLUG.fullmatch(name) or name == runs or name.startswith(runs + "-"):
                continue
            try:
                project = places.project_of(name) if folder.is_dir(follow_symlinks=False) else None
            except (HubError, OSError):
                continue
            if project is None:
                continue
            for entry in _entries(Path(folder.path)):
                session = entry.name[: -len(".jsonl")] if entry.name.endswith(".jsonl") else ""
                if not digest.SESSION_ID.fullmatch(session) or session in known or session == skip:
                    continue
                if session in taken:
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False) if entry.is_file(follow_symlinks=False) else None
                except OSError:
                    stat = None
                if stat is None or not since <= stat.st_mtime < settled:
                    continue
                mark = [stat.st_size, stat.st_mtime]
                if swept.get(session) == mark:
                    continue
                taken.add(session)
                found.append((stat.st_mtime, session, Path(entry.path), project, mark))
    return sorted(found, key=lambda item: item[0], reverse=True)


def _sweep_digests(url: str, places, skip, line: Line, now: float, deadline: float) -> int:
    digests = digest.DigestState(hub_dir(), url)
    since, settled = now - digest.SWEEP_DAYS * 86400, now - SWEEP_SETTLE_SECONDS
    try:
        swept = digests.swept()
        found = _unpushed(places, digests.sessions(), swept, skip, since, settled)
        seen, marked = {}, 0
        for _, session, transcript, project, mark in found[:SWEEP_READS]:
            if time.monotonic() > deadline:
                break
            messages, cwd = digest.head(transcript)
            if messages < digest.MIN_MESSAGES:
                seen[session] = mark
                continue
            where = cwd or str(transcript.parent)
            entry = {"project": project, "resolved": True, "transcript": str(transcript), "pending": True}
            digests.put(session, {**entry, "cwd": where, "dir": where})
            marked += 1
        if seen or any(mark[1] < since for mark in swept.values()):
            digests.note_swept(seen, since)
    except Exception as exc:
        line.add(failure("ended sessions not checked for a digest", exc))
        return 0
    if marked:
        line.add(f"{_plural(marked, 'session')} whose digest no hook sent, queued for the next Stop")
    return marked


@dataclass
class Outcome:
    loud: str | None = None
    quiet: str | None = None

    def say(self, quiet: str) -> None:
        self.quiet = self.quiet or quiet


def stop(payload: dict, outcome: Outcome) -> None:
    if worker_run() is not None:
        return
    queue_transcript(payload)
    _local_stop(payload)
    look_from(session_dir(payload))
    try:
        credentials = load_credentials()
    except NotSignedIn:
        return
    except HubError as exc:
        outcome.quiet = f"evo-hub: {exc}"
        return
    hub = Hub(credentials.url, credentials.token, timeout=REQUEST_TIMEOUT)
    where = session_dir(payload)
    state = HookState(hub_dir())
    _push_memories(hub, credentials.login, where, state, outcome, payload)
    _push_digests(hub, credentials.login, payload, where, state, outcome)


def session_end(payload: dict, outcome: Outcome) -> None:
    if worker_run() is not None:
        return
    queue_transcript(payload, ended=True)
    look_from(session_dir(payload))
    try:
        credentials = load_credentials()
    except NotSignedIn:
        return
    except HubError as exc:
        outcome.quiet = f"evo-hub: {exc}"
        return
    hub = Hub(credentials.url, credentials.token, timeout=REQUEST_TIMEOUT)
    _push_digests(hub, credentials.login, payload, session_dir(payload), HookState(hub_dir()), outcome)
    _local_end(payload)


def queue_transcript(payload: dict, ended: bool = False) -> None:
    from evo_agents.hub.sessions import transcripts

    with contextlib.suppress(Exception):
        transcripts.on_turn(payload, ended=ended)


def _start_transcripts() -> None:
    from evo_agents.hub.sessions import transcripts

    with contextlib.suppress(Exception):
        transcripts.on_session_start()


def _local_stop(payload: dict) -> None:
    from evo_agents.hub.local import sync as local_sync

    local_sync.on_stop(payload)


def _local_end(payload: dict) -> None:
    from evo_agents.hub.local import sync as local_sync

    local_sync.on_session_end(payload)


def _push_memories(hub: Hub, login: str, where: Path, state: HookState, outcome: Outcome, payload: dict) -> None:
    from evo_agents.hub.memory.core import MemorySync
    from evo_agents.kg.sessions import current_session_id, session_audience

    sync = MemorySync(hub, login, lock_timeout=LOCK_WAIT)
    try:
        if not sync.pending(where):
            return
        sync.audience = session_audience(current_session_id(payload))
    except (HubError, ValueError) as exc:
        outcome.say(f"evo-hub: memories not pushed: {exc}")
        return
    since = state.down_since(hub.url, _now())
    if since is not None:
        at = time.strftime("%H:%M", time.localtime(since))
        outcome.say(
            f"evo-hub: {hub.url} did not answer at {at}, so memories were not pushed; they stay here for a later Stop"
        )
        return
    try:
        report = sync.push(where)
    except HubError as exc:
        if not transient(exc):
            outcome.say(f"evo-hub: memories not pushed: {exc}")
            return
        state.mark_down(hub.url, _now())
        outcome.say(f"evo-hub: memories not pushed, the hub did not answer ({exc}); they stay here for a later Stop")
        return
    state.mark_up(hub.url)
    if report.conflicts:
        outcome.loud = (
            f"evo-hub: {_plural(len(report.conflicts), 'memory conflict')} on {hub.url}: the hub's version is kept "
            "under the name and this machine's next to it as a .conflict- copy, to merge and delete"
        )
    if report.errors:
        outcome.say(
            f"evo-hub: {_plural(len(report.errors), 'memory problem')} in the push (`evo-agents hub memory push` "
            "names them)"
        )


def _absolute(value) -> str | None:
    return value if isinstance(value, str) and value and os.path.isabs(value) else None


def _push_digests(hub: Hub, login: str, payload: dict, where: Path, state: HookState, outcome: Outcome) -> None:
    session_id, transcript = payload.get("session_id"), _absolute(payload.get("transcript_path"))
    if not isinstance(session_id, str) or not digest.SESSION_ID.fullmatch(session_id) or transcript is None:
        return
    digests = digest.DigestState(hub_dir(), hub.url)
    cwd = _absolute(payload.get("cwd")) or str(where)
    if not _push_digest(hub, login, digests, state, outcome, session_id, Path(transcript), cwd, where):
        return
    for other, entry in digests.waiting(session_id, DIGEST_BACKLOG):
        given = Path(entry["transcript"])
        at = Path(entry["dir"]) if _absolute(entry.get("dir")) else where
        if not _push_digest(hub, login, digests, state, outcome, other, given, entry.get("cwd") or str(at), at):
            return


def _push_digest(
    hub: Hub,
    login: str,
    digests: digest.DigestState,
    state: HookState,
    outcome: Outcome,
    session_id: str,
    transcript: Path,
    cwd: str,
    where: Path,
) -> bool:
    from evo_agents.hub.memory.core import MemorySync
    from evo_agents.hub.prompt_secrets import held as typed_secrets
    from evo_agents.hub.redact import redact_data

    entry = digests.get(session_id) or {}
    built = digest.build(transcript, cwd)
    if built is None or entry.get("sha256") == digest.fingerprint(built):
        if entry.get("pending"):
            digests.put(session_id, {**entry, "pending": False})
        return True
    held = {key: entry[key] for key in ("project", "resolved", "sha256", "refused_at") if key in entry}
    record = {**held, "transcript": str(transcript), "cwd": cwd, "dir": str(where), "pending": True}
    now = _now()
    digests.put(session_id, record)
    if state.down_since(hub.url, now) is not None:
        return False
    refused_at = record.get("refused_at")
    if isinstance(refused_at, (int, float)) and 0 <= now - refused_at < REFUSAL_COOLDOWN:
        return True
    try:
        if not record.get("resolved"):
            record["project"] = MemorySync(hub, login, lock_timeout=LOCK_WAIT).project_of(where)
            record["resolved"] = True
        if record["project"] is None:
            digests.put(session_id, {**record, "pending": False})
            return True
        hub.call("PUT", Digests(hub, record["project"]).path(session_id), redact_data(built, typed_secrets(hub.token)))
    except HubError as exc:
        if not transient(exc):
            digests.put(session_id, {**record, "refused_at": now})
            outcome.say(f"evo-hub: session digest not pushed: {exc}")
            return exc.status != 401
        state.mark_down(hub.url, _now())
        digests.put(session_id, record)
        outcome.say(f"evo-hub: session digest not pushed, the hub did not answer ({exc}); a later Stop pushes it")
        return False
    state.mark_up(hub.url)
    record.pop("refused_at", None)
    digests.put(session_id, {**record, "sha256": digest.fingerprint(built), "pending": False})
    return True
