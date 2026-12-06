"""What a claim holds at one rev (``Content``), how a change is checked, how two revs compare, and ``CanvasError``."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, replace
from datetime import date

from evo_agents.hub import opportunities as opportunity_model
from evo_agents.hub import problems as problem_model
from evo_agents.hub.tables.areas.canvas import (
    CELLS,
    CONFIDENCES,
    DEFAULT_DELIVERY,
    DELIVERIES,
    MAX_TEXT_CHARS,
    STATUSES,
)
from evo_agents.hub.tables.areas.srs import MAX_CODE_CHARS, code_key

CODE = re.compile(r"^(?:CL-)?([1-9][0-9]{0,8})$", re.IGNORECASE)
METRIC = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,5}$")
FEEDBACK = "feedback"
AGGREGATES = ("last", "mean", "sum", "count", "p50", "p90")
COMPARATORS = (">=", ">", "<=", "<")
MAX_CARD_TEXT_CHARS = 2_000
MAX_TENANT_CHARS = 100
MAX_SAMPLES = 1_000_000
MAX_WINDOW_DAYS = 90
MAX_LINKS = 20
LINKS = (
    "use_cases",
    "signal_keys",
    "problems",
    "opportunities",
)
PROBLEM = re.compile(problem_model.REF)
OPPORTUNITY = re.compile(opportunity_model.REF)
FIELDS = (
    "cell",
    "position",
    "text",
    "status",
    "confidence",
    "delivery",
    "test_card",
    "archived",
    *LINKS,
)
CARD_FIELDS = (
    "hypothesis",
    "test",
    "metric",
    "aggregate",
    "window_days",
    "comparator",
    "threshold",
    "min_samples",
    "tenant",
    "deadline",
)


class CanvasError(Exception):
    def __init__(self, status: int, message: str, detail: list | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.detail = detail


def code(number: int) -> str:
    return f"CL-{number}"


def number_of(ref: str) -> int:
    matched = CODE.match(ref.strip())
    if matched is None:
        raise CanvasError(422, f"{ref!r} names no claim: a claim is named CL-<number>, as CL-3")
    return int(matched.group(1))


@dataclass(frozen=True)
class Content:
    cell: str
    position: int
    text: str
    status: str = "assumption"
    confidence: str = "medium"
    delivery: str = DEFAULT_DELIVERY
    test_card: dict | None = None
    archived: bool = False
    use_cases: tuple[str, ...] = ()
    signal_keys: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    opportunities: tuple[str, ...] = ()

    def as_json(self) -> dict:
        return {**asdict(self), **{name: list(getattr(self, name)) for name in LINKS}}

    @classmethod
    def from_json(cls, value: dict) -> Content:
        found = {name: value[name] for name in FIELDS if name in value}
        return cls(**{**found, **{name: tuple(found[name] or ()) for name in LINKS if name in found}})


def _text(name: str, value, high: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > high:
        raise CanvasError(422, f"{name} takes text of 1 to {high} characters")
    return value


def _choice(name: str, value, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise CanvasError(422, f"{name} is one of {', '.join(choices)}; {value!r} is not")
    return value


def _integer(name: str, value, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CanvasError(422, f"{name} takes a whole number from {low} to {high}")
    return value


def _metric(value) -> str:
    if value != FEEDBACK and not (isinstance(value, str) and METRIC.match(value)):
        raise CanvasError(
            422, f"test_card.metric is a signal's key, as kb.search.zero_result_rate, or {FEEDBACK}; {value!r} is not"
        )
    return value


def _threshold(value) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise CanvasError(422, "test_card.threshold takes a finite number")
    return value


def _deadline(value) -> str:
    try:
        return (value if isinstance(value, date) else date.fromisoformat(str(value))).isoformat()
    except ValueError:
        raise CanvasError(422, f"test_card.deadline takes a day as YYYY-MM-DD; {value!r} is not") from None


def _links(name: str, value, one) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or len(value) > MAX_LINKS:
        raise CanvasError(422, f"{name} takes a list of at most {MAX_LINKS}")
    found: dict[str, str] = {}
    for item in value:
        checked = one(item)
        found.setdefault(code_key(checked), checked)
    return tuple(sorted(found.values(), key=code_key))


def _use_case(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CODE_CHARS:
        raise CanvasError(
            422, f"use_cases takes the codes of use cases, as UC ORD-1, of 1 to {MAX_CODE_CHARS} characters"
        )
    return " ".join(value.split())


def _signal_key(value) -> str:
    if not (isinstance(value, str) and METRIC.match(value)):
        raise CanvasError(
            422, f"signal_keys takes the keys of signals, as kb.search.zero_result_rate; {value!r} is not"
        )
    return value


def _problem(value) -> str:
    if not (isinstance(value, str) and PROBLEM.match(value.strip())):
        raise CanvasError(422, f"problems takes the codes of problems of the project, as P-3; {value!r} is not")
    return value.strip()


def _opportunity(value) -> str:
    if not (isinstance(value, str) and OPPORTUNITY.match(value.strip())):
        raise CanvasError(
            422, f"opportunities takes the codes of opportunities of the project, as O-3; {value!r} is not"
        )
    return value.strip()


def checked_use_cases(value) -> tuple[str, ...]:
    return _links("use_cases", value, _use_case)


def checked_signal_keys(value) -> tuple[str, ...]:
    return _links("signal_keys", value, _signal_key)


def checked_problems(value) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or len(value) > MAX_LINKS:
        raise CanvasError(422, f"problems takes a list of at most {MAX_LINKS}")
    found = {_problem(item) for item in value}
    return tuple(sorted(found, key=problem_model.number_of))


def checked_opportunities(value) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or len(value) > MAX_LINKS:
        raise CanvasError(422, f"opportunities takes a list of at most {MAX_LINKS}")
    found = {_opportunity(item) for item in value}
    return tuple(sorted(found, key=opportunity_model.number_of))


CARD_CHECKS = {
    "hypothesis": lambda v: _text("test_card.hypothesis", v, MAX_CARD_TEXT_CHARS),
    "test": lambda v: _text("test_card.test", v, MAX_CARD_TEXT_CHARS),
    "metric": _metric,
    "aggregate": lambda v: _choice("test_card.aggregate", v, AGGREGATES),
    "window_days": lambda v: _integer("test_card.window_days", v, 1, MAX_WINDOW_DAYS),
    "comparator": lambda v: _choice("test_card.comparator", v, COMPARATORS),
    "threshold": _threshold,
    "min_samples": lambda v: _integer("test_card.min_samples", v, 1, MAX_SAMPLES),
    "tenant": lambda v: _text("test_card.tenant", v, MAX_TENANT_CHARS),
    "deadline": _deadline,
}


def checked_card(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise CanvasError(422, "test_card takes an object")
    unknown = sorted(set(value) - set(CARD_FIELDS))
    if unknown:
        raise CanvasError(
            422, f"a test card has no field {', '.join(unknown)}; its fields are {', '.join(CARD_FIELDS)}"
        )
    card = {name: CARD_CHECKS[name](value[name]) for name in CARD_FIELDS if value.get(name) is not None}
    return card or None


CHECKS = {
    "cell": lambda v: _choice("cell", v, CELLS),
    "position": lambda v: _integer("position", v, 0, 1_000_000),
    "text": lambda v: _text("text", v, MAX_TEXT_CHARS),
    "status": lambda v: _choice("status", v, STATUSES),
    "confidence": lambda v: _choice("confidence", v, CONFIDENCES),
    "delivery": lambda v: _choice("delivery", v, DELIVERIES),
    "test_card": checked_card,
    "use_cases": checked_use_cases,
    "signal_keys": checked_signal_keys,
    "problems": checked_problems,
    "opportunities": checked_opportunities,
}


def changed(content: Content, values: dict) -> Content:
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise CanvasError(422, f"a claim has no field {', '.join(unknown)}; its fields are {', '.join(FIELDS)}")
    checked = {}
    for name, value in values.items():
        if name == "archived":
            if not isinstance(value, bool):
                raise CanvasError(422, "archived takes true or false")
            checked[name] = value
        elif name in LINKS:
            checked[name] = CHECKS[name](value or [])
        elif name == "test_card" or value is not None:
            checked[name] = CHECKS[name](value)
        else:
            raise CanvasError(422, f"{name} cannot be cleared")
    return replace(content, **checked)


def _flat(content: Content | None) -> dict:
    if content is None:
        return {}
    values = {name: getattr(content, name) for name in FIELDS if name != "test_card"}
    values.update({name: list(getattr(content, name)) for name in LINKS})
    card = content.test_card or {}
    values.update({f"test_card.{name}": card.get(name) for name in CARD_FIELDS})
    return values


def diff(before: Content | None, after: Content | None) -> list[dict]:
    old, new = _flat(before), _flat(after)
    names = [name for name in (*FIELDS, *(f"test_card.{n}" for n in CARD_FIELDS)) if name != "test_card"]
    return [
        {"field": name, "before": old.get(name), "after": new.get(name)}
        for name in names
        if old.get(name) != new.get(name)
    ]
