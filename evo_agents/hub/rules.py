"""The rules of the hub as it models them: pure functions and constants shared by the api, the command line and the
MCP tools. ``evo_agents.hub.server.rules`` holds the routes and the writes."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher

from evo_agents.hub.curator.corrections import fold

SCOPES = ("personal", "project", "repo")
PERSONAL, PROJECT, REPO = SCOPES
STATUSES = ("proposed", "active", "retired")
PROPOSED, ACTIVE, RETIRED = STATUSES
SOURCES = ("manual", "memory", "run", "chat", "session", "curator")
MANUAL, MEMORY, RUN, CHAT, SESSION, CURATOR = SOURCES
RECURRENCE_SOURCES = ("run", "chat", "session", "curator")
MAX_CONTENT_CHARS = 4000
MAX_NOTE_CHARS = 1000
MAX_EVIDENCE_CHARS = 1000
MAX_SOURCE_REF_CHARS = 500
MAX_REPO_CHARS = 200
MAX_PATH_CHARS = 500
MAX_LABEL_KEYS = 8
SHOWN_RECURRENCES = 20
CODE = re.compile(r"R-([1-9][0-9]{0,17})")
REF = r"^R-[1-9][0-9]{0,17}$"
FIELDS = ("content", "status", "label")
LOAD_OUTCOMES = ("loaded", "cut")
LOADED, CUT = LOAD_OUTCOMES
SHOWN_LOADS = 20
BLOCK_BYTES = 8 * 1024
BLOCK_TITLE = "# Rules"
SCOPE_ORDER = {PERSONAL: 0, REPO: 1, PROJECT: 2}
CORRECTION_SOURCES = RECURRENCE_SOURCES
PROPOSAL_DAYS = 7
EXPIRED_NOTE = f"expired: nobody answered the proposal in {PROPOSAL_DAYS} days"
DROPPED_NOTE = "dropped by the person it was proposed to"
SAME_WORDS = 0.6
SIGNAL_KEY = "delivery.repeat_correction_rate"
SIGNAL_SOURCE = "hub.rule_upkeep"
INGEST_KEY = "hub-rules"
NOTICE = "rule_proposed"
NO_PROPOSAL_KINDS = ("command", "browser", "question")
PROPOSE_COMMAND = "evo-agents worker rule propose"
PROPOSE_RULE = (
    "- When a person corrects you (says you did something wrong, or repeats what they told you before), propose the "
    f"rule they mean once you have fixed it: `{PROPOSE_COMMAND} --content TEXT --evidence TEXT [--scope project|"
    "personal|repo:NAME[:PATH]] [--of R-N]`, with the rule in one line and their words as evidence. The hub shows it "
    "to them to accept, edit or drop; one that repeats an active rule (name it with --of) counts as a recurrence of it."
)


def code(number: int) -> str:
    return f"R-{number}"


def number_of(ref: str) -> int | None:
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def parse_scope(text: str) -> tuple[str, str | None, str | None]:
    if text in (PERSONAL, PROJECT):
        return text, None, None
    kind, _, rest = text.partition(":")
    repo, _, path = rest.partition(":")
    if kind != REPO or not repo:
        raise ValueError(f"a scope is personal, project, repo:NAME or repo:NAME:PATH, not {text!r}")
    return REPO, repo, path.strip("/") or None


def scope_text(rule: Mapping) -> str:
    if rule.get("scope") != REPO:
        return str(rule.get("scope"))
    return f"repo:{rule.get('repo')}" + (f":{rule['path']}" if rule.get("path") else "")


def changed(before: Mapping, after: Mapping) -> list[str]:
    return [name for name in FIELDS if before.get(name) != after.get(name)]


def ordered(found: list, key=lambda rule: rule) -> list:

    def rank(item):
        rule = key(item)
        return (
            SCOPE_ORDER.get(rule.get("scope"), len(SCOPE_ORDER)),
            -int(rule.get("recurrences") or 0),
            rule["number"],
        )

    return sorted(found, key=rank)


def line(rule: Mapping) -> str:
    said = " ".join(str(rule.get("content") or "").split())
    return f"- {code(rule['number'])} ({scope_text(rule)}): {said}"


def block(intro: str, found: list, room: int = BLOCK_BYTES) -> tuple[str, list[int], list[int]]:
    head = [BLOCK_TITLE, intro]
    budget, lines, taken, cut = min(room, BLOCK_BYTES), [], [], []
    for index, rule in enumerate(found):
        said = line(rule)
        if len("\n".join([*head, *lines, said]).encode()) + 1 > budget:
            cut.append(index)
            continue
        lines.append(said)
        taken.append(index)
    if not lines:
        return "", [], list(range(len(found)))
    return "\n".join([*head, *lines]) + "\n", taken, cut


def words_of(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", fold(text)))


def closeness(left: str, right: str) -> float:
    a, b = words_of(left), words_of(right)
    if not a or not b:
        return 0.0
    return max(len(a & b) / (len(a) * len(b)) ** 0.5, SequenceMatcher(None, fold(left), fold(right)).ratio())


def matching(content: str, active: Iterable[Mapping], named: int | None = None) -> Mapping | None:
    held = list(active)
    if named is not None:
        return next((rule for rule in held if rule.get("id") == named), None)
    best, score = None, SAME_WORDS
    for rule in held:
        found = closeness(content, str(rule.get("content") or ""))
        if found >= score:
            best, score = rule, found
    return best


def repeat_rate(corrections: int, repeats: int) -> float | None:
    return None if corrections <= 0 else round(100.0 * repeats / corrections, 2)
