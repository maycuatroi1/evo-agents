"""A run's model chosen by its difficulty and the project's Token strategy (docs/hub.md, policy routing): the rules
the hub and the worker share. Standard library only: the worker imports it."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

LEVELS = EASY, MEDIUM, HARD = ("easy", "medium", "hard")
FALLBACK = MEDIUM
ROUTED_KINDS = ("step", "plan", "author", "task", "chat", "question")
ROUTED_RUNTIMES = ("claude-code", "opencode", "codex", "any")
NATIVE_RUNTIME = "claude-code"
STRATEGIES = SURPLUS_FIRST, COST_FIRST, QUOTA_BURN = ("surplus-first", "cost-first", "quota-burn")
DEFAULT_STRATEGY = SURPLUS_FIRST
SCORER_OFF = "off"
SOURCES = ("plan", "rule", "role", "scorer", "fallback")
BRANCHES = LADDER, OVERFLOW = ("ladder", "overflow")
HUB_KEYS = ("source", "reason", "strategy", "branch", "escalated_from", "gateway", "quota", "pending", "choices")
MAX_PROMPT_CHARS = 12_000
MAX_ERROR_CHARS = 300
MAX_REASON_CHARS = 300
SHORT_QUESTION_CHARS = 600
SHORT_PROMPT_CHARS = 200
SCORER_PROMPT = """Rate how hard the coding task below is for an AI coding agent, as one word:
easy: a small, local change with an obvious way to do and check it;
medium: a change across a few files, or one that needs some reading of the code first;
hard: a design across modules, a migration, concurrency or security, or a task whose way is unclear.
Answer with the word alone: easy, medium or hard.

The task:

{prompt}"""

HARD_WORDS = re.compile(
    r"\b(migrat\w*|security|secure|vulnerab\w*|cve-\d+|concurren\w*|race condition|deadlock|encrypt\w*|"
    r"architect\w*|redesign)\b|bảo mật|lỗ hổng|kiến trúc",
    re.IGNORECASE,
)
EASY_WORDS = re.compile(
    r"\b(docs?|documentation|readme|changelog|typo|markdown|export\w*|translat\w*|comment|wording|spelling)\b|"
    r"tài liệu|chính tả|dịch",
    re.IGNORECASE,
)
SHIP_WORDS = re.compile(r"\b(merge|deploy|release)\b", re.IGNORECASE)
DOC_FILE = re.compile(r"[\w./-]+\.(md|mdx|rst|txt|adoc)\b", re.IGNORECASE)
CODE_FILE = re.compile(r"[\w./-]+\.(py|pyi|ts|tsx|js|jsx|mjs|go|rs|java|kt|rb|php|cs|c|h|cpp|sql|sh|vue|svelte)\b")
EASY_ROLES = re.compile(r"doc|writer|support|translat|triage", re.IGNORECASE)
HARD_ROLES = re.compile(r"architect|security|lead|principal", re.IGNORECASE)


@dataclass(frozen=True)
class Rating:
    difficulty: str | None
    source: str
    reason: str


@dataclass(frozen=True)
class Quota:
    weekly_left: float = 1.0
    five_hour_used: float = 0.0
    known: bool = False

    def view(self) -> dict | None:
        if not self.known:
            return None
        return {"weekly_left": round(self.weekly_left, 4), "five_hour_used": round(self.five_hour_used, 4)}


@dataclass(frozen=True)
class Choice:
    model: str
    branch: str
    reason: str


def claim_routing(policy: Mapping | None, kind: str, runtime: str, model: str | None) -> dict | None:
    routing = routing_section(policy)
    if routing is None:
        return None
    if (isinstance(model, str) and model.strip()) or kind not in ROUTED_KINDS or runtime not in ROUTED_RUNTIMES:
        return None
    return {"scorer": routing["scorer"], "ladder": {level: routing["ladder"][level] for level in LEVELS}}


def routing_section(policy: Mapping | None) -> dict | None:
    routing = (policy or {}).get("routing")
    if not isinstance(routing, Mapping) or routing.get("enabled") is not True:
        return None
    ladder = routing.get("ladder") if isinstance(routing.get("ladder"), Mapping) else {}
    if not isinstance(routing.get("scorer"), str) or any(not isinstance(ladder.get(level), str) for level in LEVELS):
        return None
    return dict(routing)


def pinned_by_profile(allowed: list[str] | tuple[str, ...] | None) -> bool:
    return allowed is not None and len(allowed) == 1


def is_gateway_model(model: str | None) -> bool:
    return isinstance(model, str) and "/" in model.strip("/")


def routed_model(routing) -> str:
    model = routing.get("model") if isinstance(routing, Mapping) else None
    return model if isinstance(model, str) else ""


def _text(*parts) -> str:
    return "\n".join(str(part) for part in parts if part)


def _docs_only(text: str) -> bool:
    docs, code = DOC_FILE.search(text) is not None, CODE_FILE.search(text) is not None
    return (docs and not code) or (not code and EASY_WORDS.search(text) is not None and not docs)


def _last(plan: Mapping | None, step: Mapping) -> bool:
    steps = plan.get("steps") if isinstance(plan, Mapping) else None
    return isinstance(steps, list) and bool(steps) and steps[-1] is step


def rate_step(step: Mapping, plan: Mapping | None = None) -> Rating:
    said = step.get("difficulty")
    if said in LEVELS:
        return Rating(said, "plan", f"the step says difficulty {said}")
    text = _text(step.get("title"), step.get("what"), step.get("where"), step.get("note"))
    if HARD_WORDS.search(_text(text, step.get("verify"))):
        return Rating(HARD, "rule", "the step is about a migration, security or a design across modules")
    if _last(plan, step) and SHIP_WORDS.search(text):
        return Rating(HARD, "rule", "the plan's last step: the tests of the whole diff, then merge and deploy")
    if _docs_only(text):  # not its verify: the files a check reads are not the files the step changes
        return Rating(EASY, "rule", "the step changes documents alone, or exports")
    if not step.get("acceptance"):
        return Rating(HARD, "rule", "a prescribed step, without acceptance: its operations exactly as written")
    return Rating(MEDIUM, "rule", "an outcome step")


def rate_prompt(kind: str, prompt: str, role: str | None = None) -> Rating:
    prompt = prompt or ""
    if kind == "plan":
        return Rating(HARD, "rule", "a plan run takes every step to its end, the last one's merge included")
    if HARD_WORDS.search(prompt):
        return Rating(HARD, "rule", "the prompt speaks of a migration, security or a design across modules")
    if kind == "author":
        return Rating(MEDIUM, "rule", "an author run writes a plan")
    if kind == "question" and len(prompt.strip()) <= SHORT_QUESTION_CHARS:
        return Rating(EASY, "rule", "a short question")
    if EASY_WORDS.search(prompt) and CODE_FILE.search(prompt) is None:
        return Rating(EASY, "rule", "the prompt speaks of documents, wording or an export alone")
    if role and HARD_ROLES.search(role):
        return Rating(HARD, "role", f"the run's agent {role} does hard work")
    if role and EASY_ROLES.search(role):
        return Rating(EASY, "role", f"the run's agent {role} does easy work")
    return Rating(None, "scorer", "the prompt says nothing of its difficulty")


def with_steps(rating: Rating, steps: list[tuple[str, Rating]]) -> Rating:
    rated = [(key, step) for key, step in steps if step.difficulty in LEVELS]
    if not rated:
        return rating
    key, hardest = max(rated, key=lambda item: LEVELS.index(item[1].difficulty))
    if rating.difficulty in LEVELS and LEVELS.index(rating.difficulty) >= LEVELS.index(hardest.difficulty):
        return rating
    return Rating(hardest.difficulty, "plan", f"the hardest plan step it works on, step {key}: {hardest.reason}")


def escalate(level: str | None) -> str:
    if level not in LEVELS:
        return FALLBACK
    return LEVELS[min(LEVELS.index(level) + 1, len(LEVELS) - 1)]


def at_least(level: str, floor: str | None) -> str:
    if floor not in LEVELS:
        return level
    return LEVELS[max(LEVELS.index(level), LEVELS.index(floor))]


def _models(routing: Mapping, name: str) -> dict:
    found = routing.get(name)
    return dict(found) if isinstance(found, Mapping) else {}


def _pct(routing: Mapping, name: str, default: int) -> float:
    value = routing.get(name)
    if isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 100:
        return value / 100
    return default / 100


def choose(routing: Mapping, difficulty: str, quota: Quota | None = None) -> Choice:
    quota = quota or Quota()
    ladder, overflow = _models(routing, "ladder"), _models(routing, "overflow")
    strategy = routing.get("strategy") if routing.get("strategy") in STRATEGIES else DEFAULT_STRATEGY
    reserve, ceiling = _pct(routing, "hard_reserve_pct", 10), _pct(routing, "five_hour_ceiling_pct", 90)
    spare = quota.weekly_left > reserve and quota.five_hour_used < ceiling
    spent = quota.weekly_left <= 0 or quota.five_hour_used >= 1

    def cheap(why: str) -> Choice:
        if isinstance(overflow.get(difficulty), str):
            return Choice(overflow[difficulty], OVERFLOW, why)
        return Choice(ladder[difficulty], LADDER, f"{why}; the overflow names no {difficulty} model")

    if strategy == COST_FIRST:
        if difficulty != HARD:
            return cheap(f"cost-first: a {difficulty} run takes the cheap model")
        if not spent:
            return Choice(ladder[HARD], LADDER, "cost-first: a hard run takes the ladder's model")
        return cheap("cost-first: the subscription is used up")
    if strategy == QUOTA_BURN and spare:
        return Choice(ladder[HARD], LADDER, "quota-burn: the subscription is out of its reserve, so the strongest")
    if spare:
        return Choice(ladder[difficulty], LADDER, f"{strategy}: the subscription has its week to spend")
    if difficulty == HARD and not spent:
        return Choice(ladder[HARD], LADDER, f"{strategy}: the subscription's reserve is kept for hard work")
    why = "used up" if spent else "in its reserve or hot in its five hours"
    return cheap(f"{strategy}: the subscription is {why}")


def scorer_prompt(prompt: str) -> str:
    return SCORER_PROMPT.format(prompt=prompt[:MAX_PROMPT_CHARS])


def difficulty_of(answer: str | None) -> str | None:
    if not isinstance(answer, str):
        return None
    for word in answer.lower().replace("*", " ").replace(".", " ").replace(":", " ").split():
        if word in LEVELS:
            return word
    return None


def record(
    scorer: str,
    difficulty: str | None,
    model: str | None,
    cost_usd: float | None = None,
    error: str | None = None,
    **decided,
) -> dict:
    found = {
        "scorer": scorer,
        "difficulty": difficulty or FALLBACK,
        "scored": difficulty is not None and decided.get("source", "scorer") == "scorer",
        "model": model,
        "cost_usd": cost_usd,
        "error": error[:MAX_ERROR_CHARS] if error else None,
    }
    if isinstance(decided.get("reason"), str):
        decided["reason"] = decided["reason"][:MAX_REASON_CHARS]
    found.update({key: value for key, value in decided.items() if value is not None})
    return found
