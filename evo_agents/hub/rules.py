"""The rules of the hub as it models them (plan corrections-reach-every-run, criterion a1): pure functions and
constants, standard library only, so the api, the command line and the MCP tools share them. ``evo_agents.hub.server.
rules`` holds the routes and the writes.

A rule is one thing an agent must do or never do, said once by the person who corrected it, so that every run and
session it applies to reads it. Its scope is ``personal`` (one person's, in every project they work in), ``project``
(every run of a project) or ``repo`` (the runs of a project that work in one of its repos, under ``path`` when it
names one). Its status is ``proposed`` (waiting for a person to accept it), ``active`` (loaded) or ``retired`` (kept,
no longer loaded). It names where it came from (``source``: a correction in a run, a chat or a local session, a
memory, the Curator, or a person writing it by hand), carries a sensitivity label as every object of a project does,
and counts its recurrences: each time a correction said it again while it was active, with the words of that
correction as evidence.

Its code is ``R-<number>``, given in order on the hub and never given again: a rule is retired, never deleted. Every
write is a revision, kept. A rule is not a memory: the memory files of Claude Code keep their four types, and a
feedback memory stays its writer's own; ``evo-agents hub rule set --from-memory NAME`` copies one into a rule that
keeps a link to it.

The active rules reach the agents they apply to as a block (``block``): the prompt of every run but a command, chat
runs too (``evo_agents.hub.server.context_rules``, policy key ``context.rules``), and the context a local session of
the evo-hub plugin starts with (``evo_agents.hub.hooks``). The block lists the personal rules first, then the rules of
a repo, then those of the project, each by recurrences then code, within BLOCK_BYTES of its own: a rule whose line does
not fit is cut, and the hub records it as such for the run (``LOAD_OUTCOMES``).

When a person corrects an agent, the agent proposes a rule (``evo-agents worker rule propose`` in a run, ``evo-agents
hub rule propose`` or the MCP tool ``rule_propose`` in a local session) with the words of the correction as evidence.
A proposal that says what an active rule in its reach says already (``matching``: the rule it names, else the one
whose words are closest, at SAME_WORDS or more) is a recurrence of that rule, not a new rule; any other is a proposed
rule shown to the person who corrected, to accept, edit or drop, which expires (is retired) after PROPOSAL_DAYS with no
answer. Each day the hub posts SIGNAL_KEY for each project with rules: the share of the corrections of the day before
that said an active rule again.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher

from evo_agents.hub.curator.corrections import fold

SCOPES = ("personal", "project", "repo")
PERSONAL, PROJECT, REPO = SCOPES
STATUSES = ("proposed", "active", "retired")
PROPOSED, ACTIVE, RETIRED = STATUSES
SOURCES = ("manual", "memory", "run", "chat", "session", "curator")  # where a rule, or a recurrence, came from
MANUAL, MEMORY, RUN, CHAT, SESSION, CURATOR = SOURCES
RECURRENCE_SOURCES = ("run", "chat", "session", "curator")  # where a correction that said a rule again was read
MAX_CONTENT_CHARS = 4000
MAX_NOTE_CHARS = 1000
MAX_EVIDENCE_CHARS = 1000  # the words of the correction a recurrence keeps
MAX_SOURCE_REF_CHARS = 500  # run:<id>, chat:<id>/<message>, memory:<id>
MAX_REPO_CHARS = 200
MAX_PATH_CHARS = 500
MAX_LABEL_KEYS = 8
SHOWN_RECURRENCES = 20  # the newest recurrences ``show`` lists
CODE = re.compile(r"R-([1-9][0-9]{0,17})")
REF = r"^R-[1-9][0-9]{0,17}$"  # a rule's code
FIELDS = ("content", "status", "label")  # what a revision holds
LOAD_OUTCOMES = ("loaded", "cut")  # rule_loads.outcome: in a run's prompt, or left out of it by the budget
LOADED, CUT = LOAD_OUTCOMES
SHOWN_LOADS = 20  # the newest loads ``show`` lists
BLOCK_BYTES = 8 * 1024  # the block of active rules, at most: a budget of its own, apart from the confirmed answers'
BLOCK_TITLE = "# Rules"
SCOPE_ORDER = {PERSONAL: 0, REPO: 1, PROJECT: 2}  # how a block orders the scopes
CORRECTION_SOURCES = RECURRENCE_SOURCES  # a rule or a recurrence that came from a correction
PROPOSAL_DAYS = 7  # a proposed rule nobody answered is retired after this many days
EXPIRED_NOTE = f"expired: nobody answered the proposal in {PROPOSAL_DAYS} days"
DROPPED_NOTE = "dropped by the person it was proposed to"
SAME_WORDS = 0.6  # how close the words of a proposal and of an active rule are for one to say the other
SIGNAL_KEY = "delivery.repeat_correction_rate"  # the share of a day's corrections that said an active rule again
SIGNAL_SOURCE = "hub.rule_upkeep"
INGEST_KEY = "hub-rules"  # the ingest key of a project the hub posts SIGNAL_KEY with
NOTICE = "rule_proposed"  # the notice the person a rule is proposed to gets (runs.NOTICE_KINDS)
NO_PROPOSAL_KINDS = ("command", "browser", "question")  # runs with no agent a person corrects
PROPOSE_COMMAND = "evo-agents worker rule propose"
PROPOSE_RULE = (
    "- When a person corrects you (says you did something wrong, or repeats what they told you before), propose the "
    f"rule they mean once you have fixed it: `{PROPOSE_COMMAND} --content TEXT --evidence TEXT [--scope project|"
    "personal|repo:NAME[:PATH]] [--of R-N]`, with the rule in one line and their words as evidence. The hub shows it "
    "to them to accept, edit or drop; one that repeats an active rule (name it with --of) counts as a recurrence of it."
)


def code(number: int) -> str:
    """The code of rule ``number``: R-<number>."""
    return f"R-{number}"


def number_of(ref: str) -> int | None:
    """The number ``ref`` names when it is a code (R-<number>); None otherwise."""
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def parse_scope(text: str) -> tuple[str, str | None, str | None]:
    """(scope, repo, path) of ``personal``, ``project``, ``repo:NAME`` or ``repo:NAME:PATH``; ValueError otherwise."""
    if text in (PERSONAL, PROJECT):
        return text, None, None
    kind, _, rest = text.partition(":")
    repo, _, path = rest.partition(":")
    if kind != REPO or not repo:
        raise ValueError(f"a scope is personal, project, repo:NAME or repo:NAME:PATH, not {text!r}")
    return REPO, repo, path.strip("/") or None


def scope_text(rule: Mapping) -> str:
    """How a rule's scope reads: ``personal``, ``project`` or ``repo:lumen-api:src/billing``."""
    if rule.get("scope") != REPO:
        return str(rule.get("scope"))
    return f"repo:{rule.get('repo')}" + (f":{rule['path']}" if rule.get("path") else "")


def changed(before: Mapping, after: Mapping) -> list[str]:
    """The fields of FIELDS whose value differs between two revisions, in that order."""
    return [name for name in FIELDS if before.get(name) != after.get(name)]


def ordered(found: list, key=lambda rule: rule) -> list:
    """``found`` in the order of a block: personal, repo, project, each by recurrences (most first), then code."""

    def rank(item):
        rule = key(item)
        return (
            SCOPE_ORDER.get(rule.get("scope"), len(SCOPE_ORDER)),
            -int(rule.get("recurrences") or 0),
            rule["number"],
        )

    return sorted(found, key=rank)


def line(rule: Mapping) -> str:
    """How rule ``rule`` (its ``number``, scope and content) reads in a block: one line."""
    said = " ".join(str(rule.get("content") or "").split())
    return f"- {code(rule['number'])} ({scope_text(rule)}): {said}"


def block(intro: str, found: list, room: int = BLOCK_BYTES) -> tuple[str, list[int], list[int]]:
    """The block of the rules ``found``, in that order, under ``intro``, within ``room`` and BLOCK_BYTES bytes; and the
    indexes in ``found`` of the rules it holds and of those it cut. A rule whose line does not fit is cut and the next
    ones are tried. Empty, with every rule cut, when not even one fits."""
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
    """The words of ``text`` folded (``corrections.fold``), punctuation dropped."""
    return set(re.findall(r"[a-z0-9]+", fold(text)))


def closeness(left: str, right: str) -> float:
    """How close two rules' words are, 0 to 1: the larger of the cosine of their sets of words and the likeness of
    their folded texts."""
    a, b = words_of(left), words_of(right)
    if not a or not b:
        return 0.0
    return max(len(a & b) / (len(a) * len(b)) ** 0.5, SequenceMatcher(None, fold(left), fold(right)).ratio())


def matching(content: str, active: Iterable[Mapping], named: int | None = None) -> Mapping | None:
    """The rule of ``active`` a proposal saying ``content`` says again: the one numbered ``named`` when given and
    there, else the closest at SAME_WORDS or more, else None."""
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
    """SIGNAL_KEY of a day: the percent of its ``corrections`` that were ``repeats`` of an active rule; None without
    any correction."""
    return None if corrections <= 0 else round(100.0 * repeats / corrections, 2)
