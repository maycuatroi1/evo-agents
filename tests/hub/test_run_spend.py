import pytest

from evo_agents.hub.runs import spend as run_spend
from evo_agents.hub.runs.spend import Price, goes_on, ledger, price_of, reports_of, summary


def claude(tokens: tuple, cost: float | None, **extra) -> dict:
    given, output, read, written = tokens
    usage = {
        "input_tokens": given,
        "output_tokens": output,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": written,
        "cache_creation": {"ephemeral_1h_input_tokens": written, "ephemeral_5m_input_tokens": 0},
        "speed": "standard",
    }
    body = {"usage": usage, "numTurns": 3, **extra}
    if cost is not None:
        body["cost"] = {"amount": cost, "currency": "USD"}
    return body


RUN_1919 = [
    ((134, 46016, 6897334, 135378), 3.384220375),
    ((122, 74992, 5732037, 202867), 4.446161675),
    ((116, 37400, 5626869, 123073), 2.85942031),
    ((160, 70796, 6500827, 209651), 4.58135991),
    ((34, 7394, 780475, 45464), 0.66907971),
    ((48, 5920, 969537, 35851), 0.60040441),
    ((10, 1418, 249040, 2547), 0.69898841),
]
INIT = ("output", {"raw": {"type": "system", "subtype": "init", "model": "claude-opus-5-5", "tools": []}})


def events(*bodies) -> list[tuple[str, dict]]:
    return [("usage_update", body) for body in bodies]


def only(spent: list) -> run_spend.Spend:
    (item,) = spent
    return item


def test_the_list_price_of_opus_5_5_comes_to_the_cost_claude_code_reported_for_a_turn():
    tokens, cost = RUN_1919[0]
    priced = price_of("claude-opus-5-5").of(run_spend.claude_tokens(claude(tokens, None)["usage"]))
    assert priced == pytest.approx(cost, rel=1e-3)


@pytest.mark.parametrize(
    ("name", "price"),
    [
        ("claude-opus-5-5", Price(4, 20, 0.2)),
        ("claude-opus-5-5[1m]", Price(4, 20, 0.2)),
        ("Claude-Sonnet-4-6-20260101", Price(3, 15, 0.3)),
        ("anthropic/claude-haiku-4-5", Price(1, 5, 0.1)),
        ("us.anthropic.claude-fable-5-1", Price(10, 50, 0.25)),
        ("opus", None),
        ("gpt-5-codex", None),
        ("", None),
    ],
)
def test_a_price_is_found_by_the_model_without_its_provider_context_or_date(name, price):
    assert price_of(name) == price


def test_a_cache_write_for_an_hour_costs_twice_the_input_and_one_for_five_minutes_a_quarter_more():
    price = Price(4, 20, 0.2)
    assert price.of({"cache_write": 1_000_000}) == pytest.approx(5.0)
    assert price.of({"cache_write": 1_000_000, "cache_write_1h": 1_000_000}) == pytest.approx(8.0)
    assert price.of({"input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000}) == pytest.approx(24.2)


@pytest.mark.parametrize(
    ("before", "now", "expected", "on"),
    [
        (None, 3.0, 1.0, True),
        (3.0, 2.0, None, False),
        (3.0, 4.0, None, True),
        (3.38, 4.45, 4.27, False),
        (0.60, 0.70, 0.10, True),
        (3.0, None, 1.0, True),
    ],
)
def test_a_total_goes_on_when_its_step_is_nearer_to_what_its_turn_spent_than_the_total_itself(
    before, now, expected, on
):
    assert goes_on(before, now, expected) is on


def test_run_1919_spent_each_session_once_and_the_turn_of_its_last_session_that_went_on():
    reports = reports_of("claude-code", [INIT, *events(*(claude(t, c) for t, c in RUN_1919))], "s-1919", "opus")
    spent = only(ledger(reports))
    assert spent.model == "claude-opus-5-5", "the init message names the model, not the run's alias"
    own_turn = RUN_1919[-1][1] - RUN_1919[-2][1]
    assert spent.reported_usd == pytest.approx(sum(cost for _, cost in RUN_1919[:-1]) + own_turn)
    assert spent.estimated_usd is None, "every turn came with a cost"
    assert spent.tokens["output"] == sum(tokens[1] for tokens, _ in RUN_1919)
    assert spent.tokens["cache_write_1h"] == spent.tokens["cache_write"]
    assert spent.ends["gauge"] == RUN_1919[-1][1] and spent.ends["cost"] == RUN_1919[-1][1]


def test_a_run_that_resumes_a_session_counts_its_own_turns_from_where_the_session_stood():
    (tokens, _), (later, _) = RUN_1919[5], RUN_1919[6]
    parked = only(ledger(reports_of("claude-code", [INIT, *events(claude(tokens, 0.6))], "s", "")))
    base = {"s": {"gauge": parked.ends["gauge"], "models": {parked.model: parked.ends}}}
    resumed = reports_of("claude-code", [INIT, *events(claude(later, 0.7), claude(later, 0.8))], "s", "")
    spent = only(ledger(resumed, base))
    assert spent.reported_usd == pytest.approx(0.2), "the parked run's 0.6 is its own"
    restarted = only(ledger(reports_of("claude-code", [INIT, *events(claude(later, 0.1))], "s", ""), base))
    assert spent.tokens["output"] == 2 * later[1]
    assert restarted.reported_usd == pytest.approx(0.1), "a process that did not restore the total starts from 0"


def test_claude_code_models_are_each_models_totals_and_a_resumed_run_takes_its_share_of_each():
    def turn(opus: tuple, haiku: tuple, session: str = "s") -> dict:
        models = {
            "claude-opus-5-5": {"inputTokens": opus[0], "outputTokens": opus[1], "costUSD": opus[2]},
            "claude-haiku-5-5": {"inputTokens": haiku[0], "outputTokens": haiku[1], "costUSD": haiku[2]},
        }
        return claude((1, 10, 0, 0), opus[2] + haiku[2], models=models, session_id=session)

    first = ledger(reports_of("claude-code", events(turn((10, 100, 1.0), (5, 5, 0.01))), "run-session", ""))
    assert {item.session for item in first} == {"s"}, "the report's session wins over the run's"
    bases = {"s": {"gauge": 1.01, "models": {item.model: item.ends for item in first}}}
    later = events(turn((15, 160, 1.5), (5, 5, 0.01)), turn((18, 200, 2.0), (9, 8, 0.03)))
    spent = {item.model: item for item in ledger(reports_of("claude-code", later, "", ""), bases)}
    assert spent["claude-opus-5-5"].reported_usd == pytest.approx(1.0)
    assert spent["claude-opus-5-5"].tokens == {"input": 8, "output": 100}
    assert spent["claude-haiku-5-5"].reported_usd == pytest.approx(0.02)
    assert spent["claude-haiku-5-5"].tokens == {"input": 4, "output": 3}


def test_codex_reports_the_threads_tokens_so_far_and_no_cost_so_its_model_is_priced_or_not():
    def thread(total: int, cached: int, output: int, last: int) -> dict:
        usage = {"inputTokens": total, "cachedInputTokens": cached, "outputTokens": output, "reasoningOutputTokens": 2}
        return {"usage": usage, "last": {"inputTokens": last, "outputTokens": 0}}

    bodies = events(thread(100, 40, 9, 100), thread(300, 200, 30, 200), thread(50, 0, 5, 55))
    spent = only(ledger(reports_of("codex", bodies, "t", "gpt-5-codex")))
    assert spent.tokens == {"input": 100 + 50, "cache_read": 200, "output": 35, "reasoning": 4}
    assert spent.reported_usd is None and spent.estimated_usd is None, "no list price for the model"
    priced = only(ledger(reports_of("codex", bodies[:1], "t", "claude-sonnet-4-6")))
    assert priced.estimated_usd == pytest.approx((60 * 3 + 9 * 15 + 40 * 0.3) / 1e6)


def test_opencode_steps_add_up_by_the_model_each_names():
    bodies = events(
        {"usage": {"input": 10, "output": 4, "reasoning": 1, "cache": {"read": 7}}, "cost": 0.25, "model": "m-a"},
        {"usage": {"input": 6, "output": 2}, "cost": {"amount": 0.5, "currency": "USD"}, "model": "m-a"},
        {"usage": {"input": 3, "output": 1}, "cost": 0.1},
    )
    spent = {item.model: item for item in ledger(reports_of("opencode", bodies, "", "m-run"))}
    assert spent["m-a"].reported_usd == pytest.approx(0.75)
    assert spent["m-a"].tokens == {"input": 16, "output": 7, "cache_read": 7, "reasoning": 1}
    assert spent["m-run"].reported_usd == pytest.approx(0.1)


def test_a_local_session_is_estimated_until_a_cost_state_reports_and_after_it_again():
    def message(output: int) -> dict:
        return {"source": "local", "scope": "delta", "models": {"claude-opus-5-5": {"outputTokens": output}}}

    state = {
        "source": "local",
        "scope": "total",
        "cost": 0.5,
        "models": {"claude-opus-5-5": {"outputTokens": 1500, "costUSD": 0.45}, "claude-haiku-5-5": {"costUSD": 0.05}},
    }
    live = only(ledger(reports_of(None, events(message(1000), message(500)), "sid", "")))
    assert live.reported_usd is None and live.estimated_usd == pytest.approx(1500 * 20 / 1e6)
    spent = {
        item.model: item
        for item in ledger(reports_of(None, events(message(1000), message(500), state, message(100)), "sid", ""))
    }
    opus = spent["claude-opus-5-5"]
    assert opus.reported_usd == pytest.approx(0.45), "the cost-state holds the messages before it"
    assert opus.estimated_usd == pytest.approx(100 * 20 / 1e6), "the message after it is priced"
    assert opus.tokens == {"output": 1600}
    assert spent["claude-haiku-5-5"].reported_usd == pytest.approx(0.05)


def test_the_usage_a_worker_reported_stands_for_reports_that_were_not_kept():
    usage = {"input_tokens": 14, "output_tokens": 250, "cache_read_input_tokens": 21000, "total_cost_usd": 2.75}
    report = run_spend.usage_report("claude-code", usage, "s", "claude-opus-5-5")
    spent = only(ledger([report], {"s": {"gauge": 2.0, "models": {"claude-opus-5-5": {"cost": 2.0}}}}))
    assert spent.reported_usd == pytest.approx(0.75)
    assert run_spend.usage_report("codex", None, "s", "m") is None
    assert only(ledger([run_spend.usage_report("northwind/acp", {"cost": 0.9}, "", "")])).reported_usd == 0.9


def test_reports_of_nothing_spent_and_odd_bodies_make_no_spend():
    odd = events("text", {"usage": {"input_tokens": "12"}}, {"cost": {"amount": 1, "currency": "EUR"}}, {})
    assert ledger(reports_of("claude-code", odd, "", "")) == []


def test_the_summary_adds_a_runs_sessions_up_by_model_the_dearest_first():
    spent = [
        run_spend.Spend("a", "claude-haiku-5-5", {"input": 5}, None, 0.01, 1, {}),
        run_spend.Spend("a", "claude-opus-5-5", {"input": 10, "output": 2}, 1.0, None, 2, {}),
        run_spend.Spend("b", "claude-opus-5-5", {"input": 1}, 0.5, 0.25, 1, {}),
    ]
    found = summary(spent)
    assert [entry["model"] for entry in found["models"]] == ["claude-opus-5-5", "claude-haiku-5-5"]
    assert found["tokens"] == {"input": 16, "output": 2}
    assert found["reported_usd"] == pytest.approx(1.5) and found["estimated_usd"] == pytest.approx(0.26)
    assert spent[2].cost_usd == pytest.approx(0.75) and spent[0].cost_usd == pytest.approx(0.01)


def test_run_show_says_the_cost_and_how_it_came_then_each_model():
    from evo_agents.hub.cli.run.spend import spend_lines

    tokens = {"input": 10, "cache_read": 2000, "cache_write": 0, "output": 300, "total": 2310}
    spend = {
        "cost_usd": 1.255,
        "reported_usd": 1.25,
        "estimated_usd": 0.005,
        "tokens": tokens,
        "sessions": 1,
        "models": [
            {
                "model": "claude-opus-5-5",
                "cost_usd": 1.25,
                "reported_usd": 1.25,
                "estimated_usd": None,
                "tokens": tokens,
            },
            {"model": "", "cost_usd": 0.005, "reported_usd": None, "estimated_usd": 0.005, "tokens": {"total": 7}},
        ],
    }
    assert spend_lines(spend) == [
        (
            "spend",
            "$1.25 ($1.25 reported, $0.0050 estimated), 2,310 tokens (in 10, cache read 2,000, cache write 0, out 300), in 1 session(s)",
        ),
        ("", "claude-opus-5-5: $1.25, 2,310 tokens"),
        ("", "-: $0.0050 estimated at list prices, 7 tokens"),
    ]
    assert spend_lines(None) == []


OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"


def figures(model: str, given: int, output: int = 0, **extra) -> dict:
    cost = price_of(model).of({"input": given, "output": output})
    return {"inputTokens": given, "outputTokens": output, "costUSD": cost, **extra}


def resumed(models: dict, turn: tuple, session: str = "s", keys: list | None = None) -> dict:
    total = sum(item["costUSD"] for item in models.values())
    ordered = {name: models[name] for name in keys or models}
    return claude((turn[0], turn[1], 0, 0), total, models=ordered, session_id=session)


def run_of(bodies: list, bases: dict | None = None) -> tuple[dict, dict]:
    spent = ledger(reports_of("claude-code", events(*bodies), "", ""), bases)
    ends = {item.session: {"gauge": item.ends["gauge"], "models": {}} for item in spent}
    for item in spent:
        ends[item.session]["models"][item.model] = item.ends
    return {(item.session, item.model): item for item in spent}, ends


def test_a_resumed_session_that_adds_a_cheaper_model_takes_its_delta_and_not_the_totals_again():
    first, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    assert first["s", SONNET].tokens == {"input": 100_000}
    assert first["s", SONNET].reported_usd == pytest.approx(0.2)
    both = {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)}
    later, _ = run_of([resumed(both, (80_000, 0))], ends)
    assert later["s", SONNET].tokens == {}, "the model that did not move spent nothing in this run"
    assert later["s", SONNET].reported_usd == 0
    assert later["s", HAIKU].tokens == {"input": 80_000}
    assert later["s", HAIKU].reported_usd == pytest.approx(0.008)
    assert summary(later.values())["tokens"] == {"input": 80_000}
    assert summary(later.values())["reported_usd"] == pytest.approx(0.008)


@pytest.mark.parametrize("order", [(OPUS, SONNET), (SONNET, OPUS)])
def test_the_order_of_the_models_in_a_report_does_not_change_what_a_resumed_run_took(order):
    opus, sonnet = figures(OPUS, 10_000, 100), figures(SONNET, 20_000, 200)
    assert (opus["costUSD"], sonnet["costUSD"]) == (pytest.approx(0.042), pytest.approx(0.042))
    first, ends = run_of([resumed({OPUS: opus}, (10_000, 100))])
    assert first["s", OPUS].reported_usd == pytest.approx(0.042)
    later, _ = run_of([resumed({OPUS: opus, SONNET: sonnet}, (20_000, 200), keys=list(order))], ends)
    assert later["s", OPUS].tokens == {}
    assert later["s", OPUS].reported_usd == 0
    assert later["s", SONNET].reported_usd == pytest.approx(0.042)
    assert later["s", SONNET].tokens == {"input": 20_000, "output": 200}


def test_two_runs_of_a_session_that_switches_model_add_up_to_the_totals_it_ended_with():
    steps = [
        {SONNET: figures(SONNET, 100_000)},
        {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)},
        {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 150_000)},
        {SONNET: figures(SONNET, 130_000), HAIKU: figures(HAIKU, 150_000)},
    ]
    turns = [(100_000, 0), (80_000, 0), (70_000, 0), (30_000, 0)]
    bodies = [resumed(models, turn) for models, turn in zip(steps, turns, strict=True)]
    first, ends = run_of(bodies[:2])
    second, _ = run_of(bodies[2:], ends)
    spent = [*first.values(), *second.values()]
    assert summary(spent)["tokens"] == {"input": 130_000 + 150_000}
    assert summary(spent)["reported_usd"] == pytest.approx(figures(SONNET, 130_000)["costUSD"] + 0.015)


def test_a_model_that_comes_back_after_another_took_its_turns_adds_only_its_own_delta():
    steps = [
        {SONNET: figures(SONNET, 100_000)},
        {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)},
        {SONNET: figures(SONNET, 140_000), HAIKU: figures(HAIKU, 80_000)},
    ]
    bodies = [
        resumed(models, turn) for models, turn in zip(steps, [(100_000, 0), (80_000, 0), (40_000, 0)], strict=True)
    ]
    spent, _ = run_of(bodies)
    assert spent["s", SONNET].tokens == {"input": 140_000}
    assert spent["s", HAIKU].tokens == {"input": 80_000}


def test_a_report_repeated_unchanged_adds_nothing():
    body = resumed({SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)}, (80_000, 0))
    spent, ends = run_of([body, body, body])
    assert spent["s", SONNET].tokens == {"input": 100_000}
    assert spent["s", HAIKU].tokens == {"input": 80_000}
    again, _ = run_of([body], ends)
    assert summary(again.values())["tokens"] == {}
    assert summary(again.values())["reported_usd"] == 0


@pytest.mark.parametrize("total", [60_000, 250_000])
def test_a_session_that_starts_over_with_a_lower_or_a_higher_total_is_counted_whole(total):
    before = {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)}
    over = {SONNET: figures(SONNET, total)}
    spent, _ = run_of([resumed(before, (100_000, 0)), resumed(over, (total, 0))])
    assert spent["s", SONNET].tokens == {"input": 100_000 + total}
    assert spent["s", HAIKU].tokens == {"input": 80_000}


def test_a_field_a_report_leaves_out_is_not_counted_again_when_it_comes_back():
    def body(given: int, read: int | None) -> dict:
        extra = {} if read is None else {"cacheReadInputTokens": read}
        return resumed({SONNET: figures(SONNET, given, **extra)}, (10_000, 0))

    spent, _ = run_of([body(10_000, 500), body(20_000, None), body(30_000, 500)])
    assert spent["s", SONNET].tokens == {"input": 30_000, "cache_read": 500}


def test_the_sessions_of_the_reports_are_kept_apart():
    one = resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0), session="a")
    other = resumed({HAIKU: figures(HAIKU, 80_000)}, (80_000, 0), session="b")
    again = resumed({SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)}, (80_000, 0), session="a")
    spent, _ = run_of([one, other, again])
    assert spent["a", SONNET].tokens == {"input": 100_000}
    assert spent["a", HAIKU].tokens == {"input": 80_000}
    assert spent["b", HAIKU].tokens == {"input": 80_000}


def test_a_parent_run_keeps_the_tokens_of_its_sub_agent():
    models = {OPUS: figures(OPUS, 15_000, 600), HAIKU: figures(HAIKU, 6_000, 150)}
    spent, ends = run_of([resumed(models, (15_000, 600))])
    assert summary(spent.values())["tokens"] == {"input": 21_000, "output": 750}
    grown = {OPUS: figures(OPUS, 25_000, 900), HAIKU: figures(HAIKU, 6_000, 150)}
    later, _ = run_of([resumed(grown, (10_000, 300))], ends)
    assert summary(later.values())["tokens"] == {"input": 10_000, "output": 300}


def snapshot(sonnet: int, haiku: int, turn: int) -> dict:
    models = {SONNET: figures(SONNET, sonnet), HAIKU: figures(HAIKU, haiku)}
    body = resumed(models, (turn, 0))
    body["usage"].update(output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return body


def test_a_cheap_model_that_moved_does_not_hide_a_session_that_started_over():
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    spent, _ = run_of([snapshot(250_000, 1_000, 250_000)], ends)
    assert summary(spent.values())["tokens"] == {"input": 251_000}
    assert summary(spent.values())["reported_usd"] == pytest.approx(0.5001)


def test_the_same_snapshot_with_a_turn_the_deltas_cover_is_a_continuation():
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    spent, _ = run_of([snapshot(250_000, 1_000, 150_000)], ends)
    assert summary(spent.values())["tokens"] == {"input": 151_000}
    assert summary(spent.values())["reported_usd"] == pytest.approx(0.3001)


def test_a_larger_start_over_of_several_models_is_counted_whole():
    before = {SONNET: figures(SONNET, 100_000), HAIKU: figures(HAIKU, 80_000)}
    _, ends = run_of([resumed(before, (100_000, 0))])
    spent, _ = run_of([snapshot(300_000, 90_000, 300_000)], ends)
    assert summary(spent.values())["tokens"] == {"input": 390_000}


def test_a_child_that_outgrew_the_turn_does_not_hide_a_session_that_started_over():
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    spent, _ = run_of([snapshot(250_000, 300_000, 250_000)], ends)
    assert summary(spent.values())["tokens"] == {"input": 550_000}
    assert summary(spent.values())["reported_usd"] == pytest.approx(0.53)


def test_the_same_larger_child_with_a_turn_the_main_model_matches_is_a_continuation():
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    spent, _ = run_of([snapshot(250_000, 300_000, 150_000)], ends)
    assert summary(spent.values())["tokens"] == {"input": 450_000}
    assert summary(spent.values())["reported_usd"] == pytest.approx(0.33)


@pytest.mark.parametrize(("turn", "tokens", "usd"), [(250_000, 250_000, 0.5001), (150_000, 150_000, 0.3001)])
def test_a_child_that_leaves_out_its_input_is_no_evidence_of_a_continuation(turn, tokens, usd):
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    child = {"outputTokens": 0, "costUSD": 0.0001}
    body = resumed({SONNET: figures(SONNET, 250_000), HAIKU: child}, (turn, 0))
    body["usage"].update(output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    spent, _ = run_of([body], ends)
    assert summary(spent.values())["tokens"] == {"input": tokens}
    assert summary(spent.values())["reported_usd"] == pytest.approx(usd)


def test_a_child_that_reports_no_hour_long_cache_write_still_matches_the_turn():
    _, ends = run_of([resumed({SONNET: figures(SONNET, 100_000)}, (100_000, 0))])
    haiku = figures(HAIKU, 80_000, cacheCreationInputTokens=1_000)
    models = {SONNET: figures(SONNET, 100_000), HAIKU: haiku}
    body = claude(
        (80_000, 0, 0, 1_000), sum(item["costUSD"] for item in models.values()), models=models, session_id="s"
    )
    assert body["usage"]["cache_creation"]["ephemeral_1h_input_tokens"] == 1_000
    spent, _ = run_of([body], ends)
    assert spent["s", SONNET].tokens == {}
    assert spent["s", HAIKU].tokens == {"input": 80_000, "cache_write": 1_000}
    assert sum(summary(spent.values())["tokens"].values()) == 81_000
    assert summary(spent.values())["reported_usd"] == pytest.approx(haiku["costUSD"])
