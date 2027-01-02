"""Runs and workers as the hub models them: run states and who may move a run between them, a worker's status,
the kinds of a run's events, which plan steps are ready, and the decisions a run sends its owner. Standard library
only, so the api and the worker daemon share it; docs/workers.md describes the protocol built on it."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections.abc import Callable, Collection, Sequence
from datetime import datetime, timedelta
from typing import Literal, TypeVar, get_args

from evo_agents.hub.autonomy.card import DECISION_CATEGORIES
from evo_agents.hub.plans.core import CLOSED_STEP_STATUSES, step_key

PROTOCOL_HEADER = "X-Evo-Worker-Protocol"  # on every /v1/worker/* request; any other value is answered with 426
PROTOCOL_VERSION = "1"

HEARTBEAT_SECONDS = 15
OFFLINE_AFTER_SECONDS = 300
LEASE_SECONDS = 300
REAPER_GAP_SECONDS = LEASE_SECONDS // 2
CLAIM_WAIT_SECONDS = 25
MAX_SLOTS = 16
MAX_WORKER_PLUGINS = 16
# web/src/components/status/liveness.ts keeps the same number.
QUIET_MINUTES = 30
QUIET_KINDS = ("local", "history", "probe", "judge", "replay", "evolve")
MAX_ATTEMPTS = 3
REATTACH_SECONDS = 600
STEADY_SECONDS = 120
STEADY_GAP_SECONDS = 30
BLOCKING_LOGINS = ("unauthorized", "missing")
FAILURE_CAUSES = (
    "origin",
    "credentials",
    "missing_tool",
    "push_conflict",
    "verify_failed",
    "timeout",
    "cost_cap",
    "turn_cap",
    "time_cap",
    "checkout",
    "runtime",
    "worker_stopped",
    "branch_mismatch",
    "rate_limit",
    "account_auth",
    "account_disabled",
    "environment",
    "push_declined",
    "no_worker",
    "no_answer",
    "steps_left",
    "command_failed",
    "out_of_memory",
    "remote_unavailable",
    "model_refusal",
)
PREFLIGHT_CAUSES = ("origin", "credentials", "missing_tool", "environment")
FAILURE_CAUSE = r"^[a-z][a-z0-9_]{0,31}$"

MAX_BATCH_EVENTS = 500
MAX_BATCH_BYTES = 1024 * 1024
MAX_EVENT_BODY_BYTES = 64 * 1024
MAX_RUN_EVENTS = 20_000
RESERVED_RUN_EVENTS = 2_000
RESERVED_EVENT_KINDS = frozenset({"usage_update", "state", "system"})
MAX_RUN_REPOS = 50
MAX_MESSAGE_BYTES = 8 * 1024
MAX_INBOX_BYTES = 32 * 1024
MAX_PROMPT_BYTES = 32 * 1024
ROTATION_STANCE = (
    "- Print the names of secrets, never their values. A secret that shows in this run's output, log, transcript or "
    "events stays on the hub, which is internal: open no decision about it, give no warning about it and no call to "
    "rotate it. Say so once only when a secret left the hub, in a commit pushed, a pull request or a message to an "
    "outside service."
)
KEEP_GOING_TURNS = 3

RunKind = Literal[
    "step",
    "plan",
    "review",
    "judge",
    "author",
    "chat",
    "task",
    "replay",
    "history",
    "probe",
    "release",
    "question",
    "browser",
    "command",
    "evolve",
]
RUN_KINDS: tuple[str, ...] = get_args(RunKind)
LOCAL_KIND = "local"
ShownKind = Literal[RunKind, "local"]
SHOWN_KINDS: tuple[str, ...] = get_args(ShownKind)
PLAN_KINDS = ("step", "plan")
CURATOR_KINDS = ("review", "judge", "replay", "history", "probe", "evolve")
PLAN_RUN_AGENT = (0, 4, 0)
SESSION_PER_STEP = "session_per_step"
AUTHOR_DECISIONS = "author_decisions"
AGENT_PROFILES = "agent_profiles"
PLUGIN_RUNTIMES = "plugin_runtimes"
ENVIRONMENTS = "environments"
AGENT_PACKS = "agent_packs"
CHAT_DECISIONS = "chat_decisions"
KG_SYNC = "kg_sync"
LAZY_CHAT_REPOS = "lazy_chat_repos"
UPDATE_NOW = "update_now"
MERGE_JUDGE = "merge_judge"
CLONES_CHECKOUTS = "clones_checkouts"
AUTONOMY = "autonomy"
AUTONOMY_RUNTIME = "claude-code"
REPOLESS_REVIEW = "repoless_review"
PROBE_CHANGE_ARMS = "probe_change_arms"
AGENT_HOME = "agent_home"
REATTACH = "reattach"
CONTEXT_REPOS = "context_repos"
BROWSER = "browser"
MAX_BROWSERS = 64
BROWSER_INSTALL = "browser_install"
DOCTOR_REPORT = "doctor_report"
DOCTOR_EVERY_SECONDS = 24 * 3600
DOCTOR_FRESH_SECONDS = 48 * 3600
SKILL_SYNC = "skill_sync"
SKILL_SYNC_EVERY_SECONDS = 6 * 3600
LIMIT_WAITS = "limit_waits"
TASK_LIMIT_WAITS = "task_limit_waits"
REMOTE_PROBES = "remote_probes"
WORKER_FEATURES = (
    SESSION_PER_STEP,
    AUTHOR_DECISIONS,
    AGENT_PROFILES,
    PLUGIN_RUNTIMES,
    ENVIRONMENTS,
    AGENT_PACKS,
    CHAT_DECISIONS,
    KG_SYNC,
    LAZY_CHAT_REPOS,
    UPDATE_NOW,
    MERGE_JUDGE,
    CLONES_CHECKOUTS,
    AUTONOMY,
    AGENT_HOME,
    BROWSER,
    DOCTOR_REPORT,
    BROWSER_INSTALL,
    SKILL_SYNC,
    REPOLESS_REVIEW,
    REATTACH,
    PROBE_CHANGE_ARMS,
    CONTEXT_REPOS,
    LIMIT_WAITS,
    REMOTE_PROBES,
    TASK_LIMIT_WAITS,
)
HUB_FEATURES = WORKER_FEATURES
NETWORK_NAME = r"^[a-z0-9][a-z0-9._-]{0,39}$"
NETWORK_TARGET = r"^[A-Za-z0-9._:\[\]-]{1,253}:[0-9]{1,5}$"
NETWORK_LABEL = "net"
NETWORK_FRESH_SECONDS = 300
NETWORK_ERRORS = ("dns", "timeout", "refused", "no_route")
MAX_NETWORK_TARGETS = 20
MAX_PROJECT_NETWORKS = 50
MAX_PROBED_NETWORKS = 200
NETWORK_WAIT = "network"
NETWORK_HANDOVER_SECONDS = 3600
NETWORK_UNREACHABLE = "network_unreachable"
Runtime = Literal["claude-code", "opencode", "codex"]
RUNTIMES: tuple[str, ...] = get_args(Runtime)
RUNTIME_NAME = "^(" + "|".join(("any", *RUNTIMES)) + r"|[a-z][a-z0-9-]{0,62}/[a-z][a-z0-9_-]{0,62})$"
HUB_RUNTIME = "hub"
MAX_MODEL_CHARS = 200
EFFORT_NAME = r"^[a-z][a-z0-9_-]{0,31}$"
MAX_RUNTIME_MODELS = 200
MAX_RUNTIME_LOGINS = 50
MAX_EVIDENCE_BYTES = 16 * 1024
Mode = Literal["headless", "interactive"]
MODES: tuple[str, ...] = get_args(Mode)
Approval = Literal["auto", "review"]
APPROVALS: tuple[str, ...] = get_args(Approval)
CONTROLS = ("cancel", "takeover", "handback", "terminal_open", "park", "finish", "inbox", "decisions", "drain")


def runtime_name(value: str) -> str:
    if re.fullmatch(RUNTIME_NAME, value):
        return value
    raise argparse.ArgumentTypeError(f"{value!r} is not any, one of {', '.join(RUNTIMES)}, or <plugin>/<name>")


DECISION_WAIT_SECONDS = 10 * 60
PARKED_DAYS = 7
Priority = Literal["urgent", "high", "medium", "low"]
PRIORITIES: tuple[str, ...] = get_args(Priority)
DEFAULT_PRIORITY = "medium"
LONGEST_TIMEOUT_MIN = 24 * 60
RESUME_KINDS = ("plan", "author", "chat", "task")
SESSION_KINDS = RESUME_KINDS
PlanTimeout = Literal[2, 4, 8, 24]
PLAN_TIMEOUT_CHOICES: tuple[int, ...] = get_args(PlanTimeout)

HeldState = Literal["leased", "running", "interactive", "verifying", "waiting"]
HELD_STATES: tuple[str, ...] = get_args(HeldState)
ActiveState = Literal["queued", HeldState, "review", "parked"]
ACTIVE_STATES: tuple[str, ...] = get_args(ActiveState)
TerminalState = Literal["done", "failed", "lost", "cancelled"]
TERMINAL_STATES: tuple[str, ...] = get_args(TerminalState)
RunState = Literal[ActiveState, TerminalState]
RUN_STATES: tuple[str, ...] = get_args(RunState)
LOCAL_STATES = ("running", "waiting", "idle", "ended")
LocalOnlyState = Literal["idle", "ended"]
LOCAL_ONLY_STATES: tuple[str, ...] = get_args(LocalOnlyState)
ShownState = Literal[RunState, LocalOnlyState]
SHOWN_STATES: tuple[str, ...] = get_args(ShownState)
LOCAL_SILENT_SECONDS = 24 * 3600
MAX_LOCAL_FIELD = 500
CLOCK_STATES = ("leased", "running", "interactive", "verifying")
TAKEOVER_STATES = ("leased", "running")
HANDBACK_STATES = ("interactive",)
MESSAGE_STATES = ("queued", *HELD_STATES)
FOLLOW_UP_KINDS = ("plan", "step", "author")
FOLLOW_UP_STATES = ("done", "failed")
FollowUp = Literal["reopened", "fresh"]
FOLLOW_UPS: tuple[str, ...] = get_args(FollowUp)
FollowUpOutcome = Literal["reopened", "fresh", "refused"]
FOLLOW_UP_KEEP = timedelta(days=7)
FOLLOW_UP_OFFLINE = timedelta(minutes=30)
ACTORS = ("worker", "owner", "reaper")

_W, _O, _R = frozenset({"worker"}), frozenset({"owner"}), frozenset({"reaper"})
_HELD_EXITS = {"failed": _W | _R, "cancelled": _W | _R, "lost": _R}

TRANSITIONS: dict[str, dict[str, frozenset[str]]] = {
    "queued": {"leased": _W, "cancelled": _O | _R, "failed": _R},
    "leased": {"running": _W, "interactive": _W, **_HELD_EXITS},
    "running": {"interactive": _W, "verifying": _W, "waiting": _W, **_HELD_EXITS},
    "interactive": {"running": _W, "verifying": _W, **_HELD_EXITS},
    "verifying": {"done": _W, "review": _W, **_HELD_EXITS},
    "waiting": {"running": _W, "parked": _R, **_HELD_EXITS},
    "review": {"done": _O, "cancelled": _O},
    "parked": {"done": _O | _R, "cancelled": _O | _R},
    **{state: {} for state in TERMINAL_STATES},
}

LOCAL_DECISION_CATEGORY = "question"
LOCAL_DECISION_CATEGORIES = (*DECISION_CATEGORIES, LOCAL_DECISION_CATEGORY)
CHAT_DECISION_CATEGORY = "triage"
ASKED_DECISION_CATEGORIES = (*DECISION_CATEGORIES, CHAT_DECISION_CATEGORY)
RELEASE_DECISION_CATEGORY = "release"
LOOP_DECISION_CATEGORY = "loop"
AUTONOMY_DECISION_CATEGORY = "autonomy"
HUB_DECISION_CATEGORIES = (RELEASE_DECISION_CATEGORY, LOOP_DECISION_CATEGORY, AUTONOMY_DECISION_CATEGORY)
OUTLIVING_DECISION_CATEGORIES = (RELEASE_DECISION_CATEGORY, LOOP_DECISION_CATEGORY)
WAIT_DECISION_CATEGORY = "wait"
MAX_WAIT_DAYS = PARKED_DAYS
SHOWN_DECISION_CATEGORIES = (
    *LOCAL_DECISION_CATEGORIES,
    CHAT_DECISION_CATEGORY,
    *HUB_DECISION_CATEGORIES,
    "login",
    WAIT_DECISION_CATEGORY,
)
DECISION_STATES = ("open", "answered", "expired", "cancelled")
DECISION_OPTIONS = (2, 6)
OPTION_KEY = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$"
MAX_DECISION_CONTEXT_BYTES = 16 * 1024
MAX_QUESTION_CHARS = 2000
MAX_ANSWER_BYTES = 4 * 1024
MAX_NOTICE_BODY_BYTES = 16 * 1024
MAX_NOTICE_COMMITS = 100
WORKER_NOTICE_KINDS = ("push_default_branch", "merge_default_branch", "plan_finished", "run_failed")
OUTPUT_NOTICE = "run_outputs"
PROBE_REPORT_NOTICE = "curator_probe_report"
MACHINE_STOPPED_NOTICE = "machine_stopped"
RUN_STUCK_NOTICE = "run_stuck"
PLAN_IDLE_NOTICE = "plan_idle"
HUB_BEHIND_NOTICE = "hub_behind"
CHANNEL_DIGEST_NOTICE = "channel_digest"
MENTION_BRIDGE_NOTICE = "chat_mention_bridge"
DECIDE_ITEM_NOTICE = "decide_item"
CREDENTIAL_EXPIRY_NOTICE = "credential_expiry"
ITEM_KEY, ITEM_SETTLED = "item_key", "settled_at"
ITEM_STATES = ("open", "settled")
ITEM_FILTER = "item"
NOTICE_KINDS = (
    *WORKER_NOTICE_KINDS,
    "curator_brief",
    "curator_paused",
    "author_waiting",
    "chat_mention",
    "chat_added",
    "plugin_disabled",
    "builder_proposal",
    "canvas_baseline",
    "merge_paused",
    "release",
    "pm_daily",
    "pm_escalation",
    OUTPUT_NOTICE,
    "loop_paused",
    "goal_review",
    "loop_brief",
    "plugin_notice",
    AUTONOMY_DECISION_CATEGORY,
    "worker_doctor",
    "browser_needs_login",
    PROBE_REPORT_NOTICE,
    "opportunity_window",
    "market_install_request",
    "market_license_expiring",
    "today",
    "kg_optimize",
    "agent_pool_empty",
    "srs_adopt",
    "kg_pipeline",
    "system_daily_cap",
    "srs_review",
    "srs_reviewed",
    "srs_comment",
    "ops_cap",
    "ops_paused",
    "ops_digest",
    "cron_paused",
    "cron_missed",
    "run_admin_action",
    "kg_build_halted",
    "network_unreached",
    "rule_proposed",
    MACHINE_STOPPED_NOTICE,
    RUN_STUCK_NOTICE,
    PLAN_IDLE_NOTICE,
    HUB_BEHIND_NOTICE,
    CHANNEL_DIGEST_NOTICE,
    MENTION_BRIDGE_NOTICE,
    DECIDE_ITEM_NOTICE,
    "merge_held",
    CREDENTIAL_EXPIRY_NOTICE,
)
REPORT_NOTICE_KINDS = ("push_default_branch", "merge_default_branch", "plan_finished", OUTPUT_NOTICE)
REPORT_ASK = "ask"
NOTICE_AUDIENCE, NOTICE_GROUP = "audience", "group"
WATCHER = "watcher"


def report_only(kind: str | None, notice_kind: str | None, details: dict | None) -> bool:
    if kind != "notice" or notice_kind not in REPORT_NOTICE_KINDS:
        return False
    return not (isinstance(details, dict) and details.get(REPORT_ASK) is not None)


MUTABLE_NOTICE_KINDS = (OUTPUT_NOTICE, MACHINE_STOPPED_NOTICE)
OUTPUT_NOTICE_SECONDS = 60
NOTIFICATION_KINDS = ("decision", "notice", "proposal")
DIGEST_DELIVERY, CARRIED_DELIVERY = "digest", "carried"
DELIVERY_STATES = ("pending", "delivered", "failed", DIGEST_DELIVERY, CARRIED_DELIVERY)
MAX_DELIVERY_ATTEMPTS = 5

WORKER_STATUSES = ("online", "offline", "draining", "revoked")
SELF_UPDATE_STATES = ("current", "waiting", "updating", "locked", "unsupported")
SELF_UPDATE_REASON_CHARS = 500
SELF_UPDATE_ERROR_CHARS = 2000
KG_SYNC_STATES = ("ok", "failed", "skipped")
KG_SYNC_ERROR_CHARS = 500
MAX_KG_SYNC_PROJECTS = 50
MAX_KG_SYNC_SOURCES = 50
NIGHTLY_REPO_URL = "https://github.com/maycuatroi1/evo-agents"
NIGHTLY_TAG = "nightly"
UPDATE_NOW_OUTCOMES = ("current", "cancelled", "failed", "impossible")
UPDATE_NOW_DAEMON_ENDS = ("failed", "impossible")
BROWSER_INSTALL_OUTCOMES = ("installed", "cancelled", "failed", "impossible")
BROWSER_INSTALL_DAEMON_ENDS = ("failed",)
MAX_BROWSER_INSTALL_ERROR = 2000

ACP_EVENT_KINDS = (
    "agent_message_chunk",
    "agent_thought_chunk",
    "tool_call",
    "tool_call_update",
    "plan",
    "usage_update",
)
HUB_EVENT_KINDS = ("user_message", "state", "system", "output")
EVENT_KINDS = ACP_EVENT_KINDS + HUB_EVENT_KINDS
WORKER_EVENT_KINDS = ACP_EVENT_KINDS + ("system", "output")  # the hub alone writes user_message and state

EVENT_CUT_MARK = "\n[cut by the hub: the event was over {limit} bytes]"
MAX_CUT_PASSES = 64
NUL_STAND_IN = "�"  # Postgres keeps NUL out of jsonb
NUL = re.compile("\0")
SURROGATE = re.compile("[\ud800-\udfff]")
SURROGATE_STAND_IN = "\ufffd"  # UTF-8 cannot encode a lone surrogate

RESULT_DIR = ".evo-run"
WORKER_MADE = (".venv",)


def worker_made(path: str) -> bool:
    return any(part in WORKER_MADE for part in path.split("/"))


RESULT_FILE = f"{RESULT_DIR}/result.json"
PLAN_FILE = f"{RESULT_DIR}/plan.yaml"

OUTPUT_COMMAND = "evo-agents worker output"
SCRATCH_RULE = (
    "Scratch files, clones and throwaway environments go under $TMPDIR, this run's own directory, which the worker "
    "deletes once the run ends; never straight under /tmp, which nothing cleans."
)

TRUNCATION_MARK = "\n[cut by the hub: {omitted} of {total} bytes left out; the plan on the hub has the full text]"
SHORT_BYTES = 200


class RunProblem(ValueError):
    pass


class TransitionRefused(RunProblem):
    pass


def can_transition(old: str, new: str, actor: str) -> bool:
    return actor in TRANSITIONS.get(old, {}).get(new, ())


def check_transition(old: str, new: str, actor: str) -> None:
    for state in (old, new):
        if state not in TRANSITIONS:
            raise TransitionRefused(f"{state!r} is not a run state; the states are {', '.join(RUN_STATES)}")
    if actor not in ACTORS:
        raise TransitionRefused(f"{actor!r} cannot move runs; the ones who can are {', '.join(ACTORS)}")
    if old == new:
        raise TransitionRefused(f"the run is already {new}")
    if old in TERMINAL_STATES:
        raise TransitionRefused(f"the run is {old}, which is final: running the step again takes a new run")
    allowed = TRANSITIONS[old].get(new)
    if not allowed:
        raise TransitionRefused(f"a run cannot go from {old} to {new}")
    if actor not in allowed:
        who = " or the ".join(name for name in ACTORS if name in allowed)
        raise TransitionRefused(f"the {actor} cannot move a run from {old} to {new}; only the {who} can")


def check_reattach(old: str, new: str, actor: str) -> None:
    if old != "lost" or new not in HELD_STATES or actor != "reaper":
        raise TransitionRefused(f"only the reaper re-attaches a run, from lost to a held state, not {old} to {new}")


def run_seconds(spent: int, state: str, since: datetime | None, now: datetime) -> int:
    if since is None or state not in CLOCK_STATES:
        return spent
    return spent + max(0, int((now - since).total_seconds()))


def past_timeout(spent: int, state: str, since: datetime | None, now: datetime, timeout_s: int) -> bool:
    return run_seconds(spent, state, since, now) > timeout_s


def _json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _longest_string(value) -> tuple[object, object, int] | None:
    best = None
    stack = [value]
    while stack:
        node = stack.pop()
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
        for key, child in items:
            if isinstance(child, str):
                size = _json_size(child)
                if size > len(EVENT_CUT_MARK) + 16 and (best is None or size > best[2]):
                    best = (node, key, size)
            elif isinstance(child, (dict, list)):
                stack.append(child)
    return best


def _cut_strings(body: dict, limit: int) -> bool:
    mark = EVENT_CUT_MARK.format(limit=limit)
    mark_size = _json_size(mark) - 2
    for _ in range(MAX_CUT_PASSES):
        size = _json_size(body)
        if size <= limit:
            return True
        found = _longest_string(body)
        if found is None:
            return False
        node, key, _ = found
        text = node[key].removesuffix(mark)
        size -= _json_size(node[key]) - _json_size(text)
        data = text.encode()
        # a string escaped unevenly may need another pass
        ratio = (_json_size(text) - 2) / len(data)
        drop = math.ceil((size + mark_size - limit) / ratio)
        node[key] = data[: max(0, len(data) - drop)].decode("utf-8", "ignore") + mark
    return _json_size(body) <= limit


_Event = TypeVar("_Event")


def event_room(kind: str, last_seq: int) -> bool:
    return last_seq < MAX_RUN_EVENTS + (RESERVED_RUN_EVENTS if kind in RESERVED_EVENT_KINDS else 0)


def fitting_events(events: Sequence[_Event], kind: Callable[[_Event], str], last_seq: int) -> list[_Event]:
    kept, count = [], last_seq
    for event in events:
        if event_room(kind(event), count):
            kept.append(event)
            count += 1
    return kept


def fit_event_body(body: dict, limit: int = MAX_EVENT_BODY_BYTES) -> tuple[dict, bool]:
    body = without_surrogates(body)
    if _json_size(body) <= limit:
        return body, False
    copy = json.loads(json.dumps(body))
    if _cut_strings(copy, limit):
        return copy, True
    fallback = {"cut": json.dumps(body, ensure_ascii=False, separators=(",", ":"))}
    if not _cut_strings(fallback, limit):
        fallback = {"cut": EVENT_CUT_MARK.format(limit=limit).strip()}
    return fallback, True


def _mended(body: dict, bad: re.Pattern, stand_in: str) -> dict:
    copy = json.loads(json.dumps(body))
    stack = [copy]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key in [key for key in node if bad.search(key)]:
                node[bad.sub(stand_in, key)] = node.pop(key)
        items = list(node.items() if isinstance(node, dict) else enumerate(node))
        for key, child in items:
            if isinstance(child, str):
                node[key] = bad.sub(stand_in, child)
            elif isinstance(child, (dict, list)):
                stack.append(child)
    return copy


def text_without_nul(text: str) -> str:
    return NUL.sub(NUL_STAND_IN, text)


def without_nul(body: dict | list) -> dict | list:
    if "\\u0000" not in json.dumps(body):
        return body
    return _mended(body, NUL, NUL_STAND_IN)


def without_surrogates(body: dict) -> dict:
    try:
        json.dumps(body, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return _mended(body, SURROGATE, SURROGATE_STAND_IN)
    return body


def step_title(step: dict) -> str | None:
    title = step.get("title") if isinstance(step, dict) else None
    if title is None:
        return None
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in text_of(title)).split())
    return text[:SHORT_BYTES] or None


def worker_status(
    *, last_heartbeat_at: datetime | None, drained_at: datetime | None, revoked_at: datetime | None, now: datetime
) -> str:
    if revoked_at is not None:
        return "revoked"
    if last_heartbeat_at is None or now - last_heartbeat_at > timedelta(seconds=OFFLINE_AFTER_SECONDS):
        return "offline"
    if drained_at is not None:
        return "draining"
    return "online"


def takes_plan_runs(agent_version: str | None) -> bool:
    match = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", (agent_version or "").strip())
    if match is None:
        return False
    return tuple(int(part or 0) for part in match.groups()) >= PLAN_RUN_AGENT


def version_text(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def plan_steps(body: dict) -> list:
    steps = body.get("steps")
    return steps if isinstance(steps, list) else []


def step_status(step: dict):
    status = step.get("status")
    return "pending" if status is None else status


def unready_reason(body: dict, step) -> str | None:
    if not isinstance(step, dict):
        return "it is a bare string, not a mapping, so it has no status"
    if step_status(step) != "pending":
        return f"its status is {step_status(step)}, not pending"
    depends_on = step.get("depends_on")
    if depends_on is None:
        return None
    if not isinstance(depends_on, list):
        return "its depends_on is not a list of step ids"
    statuses: dict[str, object] = {}
    for index, other in enumerate(plan_steps(body)):
        if isinstance(other, dict):
            statuses.setdefault(step_key(other, index), step_status(other))
    waiting = []
    for dep in depends_on:
        key = str(dep)
        if key not in statuses:
            waiting.append(f"step {key}, which the plan does not have")
        elif statuses[key] != "done":
            waiting.append(f"step {key} ({statuses[key]})")
    return f"it waits for {', '.join(waiting)}" if waiting else None


def ready_steps(body: dict) -> list[dict]:
    return [step for step in plan_steps(body) if unready_reason(body, step) is None]


def next_session_step(body: dict, skip: Collection[str] = ()) -> tuple[str, dict] | None:
    for index, step in enumerate(plan_steps(body)):
        if not isinstance(step, dict) or step_status(step) not in ("pending", "in_progress"):
            continue
        key = step_key(step, index)
        if key not in skip and unready_reason(body, {**step, "status": "pending"}) is None:
            return key, step
    return None


def steps_to_go(body: dict) -> list[str]:
    return [
        step_key(step, index)
        for index, step in enumerate(plan_steps(body))
        if isinstance(step, dict)
        and step_status(step) in ("pending", "in_progress")
        and unready_reason(body, {**step, "status": "pending"}) is None
    ]


PLAN_RUN_ONLY_COMMAND = "worker merge-check"


def needs_plan_run(step) -> bool:
    return isinstance(step, dict) and PLAN_RUN_ONLY_COMMAND in text_of(step)


def verify_of(step) -> list[str]:
    verify = step.get("verify") if isinstance(step, dict) else None
    return [verify.strip()] if isinstance(verify, str) and verify.strip() else []


def open_verify(body: dict) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for index, step in enumerate(plan_steps(body)):
        if isinstance(step, dict) and step.get("status") not in CLOSED_STEP_STATUSES:
            key = step_key(step, index)
            found += [(key, command) for command in verify_of(step) if all(command != had for _, had in found)]
    return found


def plan_repo(plan: dict, step: dict) -> dict | None:
    repos = [entry for entry in plan.get("repos") or [] if isinstance(entry, dict)]
    name = step.get("repo")
    if name is None:
        return repos[0] if len(repos) == 1 else None
    return next((entry for entry in repos if entry.get("repo") == name), {"repo": name})


READ_ONLY = "read_only"


def context_repos(plan: dict) -> list[str]:
    named = plan.get("context_repos") if isinstance(plan, dict) else None
    names = (
        [name.strip() for name in named if isinstance(name, str) and name.strip()] if isinstance(named, list) else []
    )
    return list(dict.fromkeys(names))


def read_only(entry) -> bool:
    return isinstance(entry, dict) and entry.get(READ_ONLY) is True


def work_repos(repos) -> list[dict]:
    return [entry for entry in repos or [] if isinstance(entry, dict) and not read_only(entry)]


def read_only_names(repos) -> list[str]:
    return [entry["repo"] for entry in repos or [] if read_only(entry) and isinstance(entry.get("repo"), str)]


def clip(text: str, limit: int, mark: str = TRUNCATION_MARK) -> str:
    data = text.encode()
    if len(data) <= limit:
        return text
    longest_mark = mark.format(omitted=len(data), total=len(data)).encode()
    if len(longest_mark) >= limit:
        return data[:limit].decode("utf-8", "ignore")
    head = data[: limit - len(longest_mark)].decode("utf-8", "ignore")
    return head + mark.format(omitted=len(data) - len(head.encode()), total=len(data))


def text_of(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, ensure_ascii=False)
