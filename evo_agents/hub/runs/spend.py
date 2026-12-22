"""What a run spent: its tokens and cost by model, its own share of the agent sessions it went on in, read from the
``usage_update`` reports of each runtime (docs/workers.md)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from evo_agents.hub.runs import core as runs

TOKENS = ("input", "output", "cache_read", "cache_write")
PARTS = ("cache_write_1h", "reasoning")
FIGURES = (*TOKENS, *PARTS)
UNKNOWN = ""
SYSTEM_KINDS = ("output", "system")


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float

    def of(self, tokens: Mapping[str, float]) -> float:
        written = tokens.get("cache_write", 0)
        hour = min(tokens.get("cache_write_1h", 0), written)
        cost = tokens.get("input", 0) * self.input + tokens.get("output", 0) * self.output
        cost += tokens.get("cache_read", 0) * self.cache_read + (written - hour) * self.input * 1.25
        return (cost + hour * self.input * 2) / 1_000_000


# Anthropic's API list prices, from the claude-api skill's table; fast mode, long context and partner platforms left out.
PRICES = {
    "claude-fable-5-1": Price(10, 50, 0.25),
    "claude-mythos-5-1": Price(10, 50, 0.25),
    "claude-fable-5": Price(10, 50, 1.0),
    "claude-opus-5-5": Price(4, 20, 0.2),
    "claude-opus-5": Price(5, 25, 0.5),
    "claude-opus-4-8": Price(5, 25, 0.5),
    "claude-opus-4-7": Price(5, 25, 0.5),
    "claude-opus-4-6": Price(5, 25, 0.5),
    "claude-sonnet-5-5": Price(2, 10, 0.2),
    "claude-sonnet-5": Price(2, 10, 0.2),
    "claude-sonnet-4-6": Price(3, 15, 0.3),
    "claude-haiku-5-5": Price(0.1, 0.5, 0.01),
    "claude-haiku-4-5": Price(1, 5, 0.1),
}
_PROVIDER = re.compile(r"^(?:[a-z]{2}\.)?(?:anthropic[./])")
_SUFFIX = re.compile(r"(?:\[[^\]]*\]|[-@]\d{8})$")


def model_key(model) -> str:
    return model.strip().lower() if isinstance(model, str) and model.strip() else UNKNOWN


def price_of(model: str) -> Price | None:
    name = _PROVIDER.sub("", model_key(model))
    while (bare := _SUFFIX.sub("", name)) != name:
        name = bare
    return PRICES.get(name)


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0.0


def _map(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _usd(cost) -> float | None:
    if isinstance(cost, Mapping):
        if cost.get("currency") not in (None, "USD"):
            return None
        cost = cost.get("amount")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
        return float(cost)
    return None


def _clean(tokens: Mapping[str, float]) -> dict[str, float]:
    return {key: value for key, value in tokens.items() if value}


def claude_tokens(usage: Mapping) -> dict[str, float]:
    written = _map(usage.get("cache_creation"))
    return _clean(
        {
            "input": _number(usage.get("input_tokens")),
            "output": _number(usage.get("output_tokens")),
            "cache_read": _number(usage.get("cache_read_input_tokens")),
            "cache_write": _number(usage.get("cache_creation_input_tokens")),
            "cache_write_1h": _number(written.get("ephemeral_1h_input_tokens")),
            "reasoning": _number(_map(usage.get("output_tokens_details")).get("thinking_tokens")),
        }
    )


MODEL_USAGE_KEYS = {
    "input": "inputTokens",
    "output": "outputTokens",
    "cache_read": "cacheReadInputTokens",
    "cache_write": "cacheCreationInputTokens",
    "cache_write_1h": "cacheCreation1hInputTokens",
    "reasoning": "thinkingTokens",
}


def model_usage_tokens(usage: Mapping) -> dict[str, float]:
    return _clean({figure: _number(usage.get(key)) for figure, key in MODEL_USAGE_KEYS.items()})


def model_usage_present(usage: Mapping) -> frozenset[str]:
    return frozenset(figure for figure, key in MODEL_USAGE_KEYS.items() if key in usage)


def codex_tokens(usage: Mapping) -> dict[str, float]:

    def pick(camel: str, snake: str) -> float:
        return _number(usage.get(camel, usage.get(snake)))

    given = pick("inputTokens", "input_tokens")
    cached = min(pick("cachedInputTokens", "cached_input_tokens"), given)
    output = pick("outputTokens", "output_tokens")
    reasoning = min(pick("reasoningOutputTokens", "reasoning_output_tokens"), output)
    return _clean({"input": given - cached, "cache_read": cached, "output": output, "reasoning": reasoning})


def opencode_tokens(usage: Mapping) -> dict[str, float]:
    cache = _map(usage.get("cache"))
    reasoning = _number(usage.get("reasoning"))
    return _clean(
        {
            "input": _number(usage.get("input")),
            "output": _number(usage.get("output")) + reasoning,
            "cache_read": _number(usage.get("cache_read", cache.get("read"))),
            "cache_write": _number(usage.get("cache_write", cache.get("write"))),
            "reasoning": reasoning,
        }
    )


@dataclass
class Part:
    model: str
    tokens: dict[str, float] = field(default_factory=dict)
    tokens_total: bool = False
    cost: float | None = None
    cost_total: bool = False
    present: frozenset[str] | None = None


@dataclass
class Report:
    session: str
    parts: list[Part]
    gauge: float | None = None
    expected: float | None = None
    turn: Mapping[str, float] | None = None


def _total(tokens: Mapping[str, float]) -> float:
    return sum(tokens.get(key, 0) for key in TOKENS)


def _claude_report(body: Mapping, session: str, model: str) -> Report | None:
    usage, cost, models = _map(body.get("usage")), _usd(body.get("cost")), _map(body.get("models"))
    turn = claude_tokens(usage)
    if models:
        parts = [
            Part(
                model_key(name),
                model_usage_tokens(_map(figures)),
                True,
                _usd(_map(figures).get("costUSD")),
                True,
                model_usage_present(_map(figures)),
            )
            for name, figures in models.items()
        ]
        if cost is None:
            reported = [part.cost for part in parts if part.cost is not None]
            cost = sum(reported) if reported else None
        return Report(session, parts, cost, None, turn)
    if not turn and cost is None:
        return None
    price = price_of(model)
    expected = price.of(turn) if price is not None and turn else None
    return Report(session, [Part(model, turn, False, cost, True)], cost, expected)


def _codex_report(body: Mapping, session: str, model: str) -> Report | None:
    tokens = codex_tokens(_map(body.get("usage")))
    if not tokens:
        return None
    last = _map(body.get("last"))
    return Report(session, [Part(model, tokens, True)], _total(tokens), _total(codex_tokens(last)) if last else None)


def _opencode_report(body: Mapping, session: str, model: str) -> Report | None:
    tokens, cost = opencode_tokens(_map(body.get("usage"))), _usd(body.get("cost"))
    if not tokens and cost is None:
        return None
    return Report(session, [Part(model_key(body.get("model")) or model, tokens, False, cost, False)])


def _acp_report(body: Mapping, session: str, model: str) -> Report | None:
    tokens, cost = claude_tokens(_map(body.get("usage"))), _usd(body.get("cost"))
    if not tokens and cost is None:
        return None
    return Report(session, [Part(model, tokens, False, cost, True)], cost)


def _local_report(body: Mapping, session: str) -> Report | None:
    models, cost = _map(body.get("models")), _usd(body.get("cost"))
    total = body.get("scope") == "total"
    parts = []
    for name, figures in models.items():
        part_cost = _usd(_map(figures).get("costUSD"))
        present = model_usage_present(_map(figures))
        parts.append(Part(model_key(name), model_usage_tokens(_map(figures)), total, part_cost, total, present))
    if not parts:
        return None
    if total and cost is None:
        reported = [part.cost for part in parts if part.cost is not None]
        cost = sum(reported) if reported else None
    return Report(session, parts, cost if total else None)


def report_of(runtime: str | None, body, session: str, model: str) -> Report | None:
    if not isinstance(body, Mapping):
        return None
    session = body["session_id"] if isinstance(body.get("session_id"), str) and body["session_id"] else session
    if body.get("source") == "local":
        return _local_report(body, session)
    model = model_key(body.get("model")) or model
    if runtime == "claude-code":
        return _claude_report(body, session, model)
    if runtime == "codex":
        return _codex_report(body, session, model)
    if runtime == "opencode":
        return _opencode_report(body, session, model)
    return _acp_report(body, session, model)


def usage_report(runtime: str | None, usage, session: str, model: str) -> Report | None:
    if not isinstance(usage, Mapping):
        return None
    if runtime == "claude-code":
        body = {"usage": usage, "cost": usage.get("total_cost_usd")}
    elif runtime == "opencode":
        body = {"usage": usage, "cost": usage.get("cost")}
    elif runtime == "codex":
        body = {"usage": usage}
    else:
        body = {"usage": {}, "cost": usage.get("cost")}
    return report_of(runtime, body, session, model)


def ran_locally(bodies: Iterable[object]) -> dict[str, str]:
    said = [body for body in map(_map, bodies) if body.get("source") == "local" and model_key(body.get("model"))]
    if not said:
        return {}
    model, effort = model_key(said[-1]["model"]), said[-1].get("effort")
    found = {"model_used": model} if len(model) <= runs.MAX_MODEL_CHARS else {}
    if isinstance(effort, str) and re.fullmatch(runs.EFFORT_NAME, effort):
        found["effort_used"] = effort
    return found


def init_model(body) -> str | None:
    raw = _map(_map(body).get("raw"))
    if raw.get("type") == "system" and raw.get("subtype") == "init":
        return model_key(raw.get("model")) or None
    return None


def reports_of(runtime: str | None, events: Iterable[tuple[str, object]], session: str, model: str) -> list[Report]:
    found = []
    for kind, body in events:
        if kind == "usage_update":
            report = report_of(runtime, body, session, model)
            if report is not None:
                found.append(report)
        elif kind in SYSTEM_KINDS:
            model = init_model(body) or model
    return found


def goes_on(before: float | None, now: float | None, expected: float | None) -> bool:
    if before is None or before <= 0 or now is None:
        return True
    if now < before:
        return False
    if expected is None:
        return True
    return abs(now - before - expected) <= abs(now - expected)


@dataclass
class _Series:
    last: float | None = None
    gained: float = 0.0
    after: float = 0.0

    def total(self, value: float, on: bool) -> None:
        before = self.last or 0.0
        self.gained += value - before if on and value >= before else value
        self.last, self.after = value, 0.0

    def delta(self, value: float) -> None:
        self.after += value

    def own(self) -> float:
        return self.gained + self.after


@dataclass
class _Model:
    tokens: dict[str, _Series] = field(default_factory=dict)
    cost: _Series = field(default_factory=_Series)
    priced: bool = False
    uncovered: dict[str, float] = field(default_factory=dict)
    reports: int = 0

    def start(self, ends: Mapping) -> None:
        self.cost.last = _number(ends.get("cost")) if ends.get("cost") is not None else None
        for key, value in _map(ends.get("tokens")).items():
            self.tokens[key] = _Series(last=_number(value))

    def take(self, part: Part, on: bool) -> None:
        self.reports += 1
        for key in FIGURES:
            if part.tokens_total and part.present is not None and key not in part.present:
                continue
            series = self.tokens.setdefault(key, _Series())
            value = part.tokens.get(key, 0.0)
            if part.tokens_total:
                series.total(value, on)
            elif value:
                series.delta(value)
        if part.cost is None:
            for key, value in part.tokens.items():
                if not part.tokens_total:
                    self.uncovered[key] = self.uncovered.get(key, 0.0) + value
            return
        self.priced, self.uncovered = True, {}
        if part.cost_total:
            self.cost.total(part.cost, on)
        else:
            self.cost.delta(part.cost)

    def moved(self, part: Part) -> bool:
        if part.cost is not None and part.cost != self.cost.last:
            return True
        for key, value in part.tokens.items():
            series = self.tokens.get(key)
            if series is None or series.last != value:
                return True
        return False

    def matches(self, part: Part, turn: Mapping[str, float]) -> bool:
        for key in TOKENS:
            if part.present is not None and key not in part.present:
                if turn.get(key, 0.0) > 0:
                    return False
                continue
            series = self.tokens.get(key)
            if abs(part.tokens.get(key, 0.0) - (series.last or 0.0 if series else 0.0) - turn.get(key, 0.0)) >= 0.5:
                return False
        return True

    def restart(self) -> None:
        for series in (*self.tokens.values(), self.cost):
            series.last = None if series.last is None else 0.0

    def ends(self) -> dict:
        tokens = {key: series.last for key, series in self.tokens.items() if series.last is not None}
        return {"cost": self.cost.last, "tokens": tokens}


@dataclass(frozen=True)
class Spend:
    session: str
    model: str
    tokens: dict[str, int]
    reported_usd: float | None
    estimated_usd: float | None
    reports: int
    ends: dict

    @property
    def cost_usd(self) -> float | None:
        if self.reported_usd is None and self.estimated_usd is None:
            return None
        return (self.reported_usd or 0.0) + (self.estimated_usd or 0.0)


def _estimate(model: str, tokens: Mapping[str, float]) -> float | None:
    price = price_of(model)
    return price.of(tokens) if price is not None and _total(tokens) else None


def _continues(before: float | None, report: Report, models: Mapping[str, _Model]) -> bool:
    if report.turn is None:
        return goes_on(before, report.gauge, report.expected)
    if not report.turn or not report.parts:
        return goes_on(before, report.gauge, None)
    fresh = _Model()
    moved = [part for part in report.parts if part.model not in models or models[part.model].moved(part)]
    if not moved:
        return goes_on(before, report.gauge, None)
    covering = [part for part in moved if models.get(part.model, fresh).matches(part, report.turn)]
    prices = [price for part in covering if (price := price_of(part.model)) is not None]
    if prices:
        return any(goes_on(before, report.gauge, price.of(report.turn)) for price in prices)
    main = price_of(max(report.parts, key=lambda part: part.cost or 0.0).model)
    return goes_on(before, report.gauge, main.of(report.turn) if main is not None else None)


def ledger(reports: Iterable[Report], bases: Mapping[str, Mapping] | None = None) -> list[Spend]:
    bases = bases or {}
    sessions: dict[str, dict[str, _Model]] = {}
    gauges: dict[str, float | None] = {}
    for report in reports:
        models = sessions.get(report.session)
        if models is None:
            base = _map(bases.get(report.session)) if report.session else {}
            models = sessions[report.session] = {}
            for name, ends in _map(base.get("models")).items():
                models.setdefault(name, _Model()).start(_map(ends))
            gauges[report.session] = _number(base.get("gauge")) if base.get("gauge") is not None else None
        on = _continues(gauges.get(report.session), report, models)
        if not on:
            for found in models.values():
                found.restart()
        if report.gauge is not None:
            gauges[report.session] = report.gauge
        for part in report.parts:
            models.setdefault(part.model, _Model()).take(part, on)
    spent = []
    for session, models in sessions.items():
        for name, found in models.items():
            if not found.reports:
                continue
            tokens = {key: round(series.own()) for key, series in found.tokens.items() if series.own() > 0}
            reported = found.cost.own() if found.priced else None
            estimated = _estimate(name, found.uncovered if found.priced else tokens)
            ends = {**found.ends(), "gauge": gauges.get(session)}
            spent.append(Spend(session, name, tokens, reported, estimated, found.reports, ends))
    return spent


def summary(spent: Iterable[Spend]) -> dict:
    by_model: dict[str, dict] = {}
    for item in spent:
        entry = by_model.setdefault(
            item.model, {"model": item.model, "tokens": {}, "reported_usd": None, "estimated_usd": None}
        )
        for key, value in item.tokens.items():
            entry["tokens"][key] = entry["tokens"].get(key, 0) + value
        for key in ("reported_usd", "estimated_usd"):
            value = getattr(item, key)
            if value is not None:
                entry[key] = (entry[key] or 0.0) + value
    models = sorted(
        by_model.values(), key=lambda entry: -((entry["reported_usd"] or 0) + (entry["estimated_usd"] or 0))
    )
    tokens: dict[str, int] = {}
    for entry in models:
        for key, value in entry["tokens"].items():
            tokens[key] = tokens.get(key, 0) + value
    reported = [entry["reported_usd"] for entry in models if entry["reported_usd"] is not None]
    estimated = [entry["estimated_usd"] for entry in models if entry["estimated_usd"] is not None]
    return {
        "tokens": tokens,
        "reported_usd": sum(reported) if reported else None,
        "estimated_usd": sum(estimated) if estimated else None,
        "models": models,
    }
