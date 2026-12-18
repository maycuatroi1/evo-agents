import random

import pytest

from evo_agents.hub.kg.runs import optimize as opt
from evo_agents.kg.rank import core as rank
from evo_agents.kg.rank import explore


def label(rank_: int, p: float, clicked: bool, grep: bool = False, cid: str = "n1") -> dict:
    return {
        "results": [{"id": "x", "rank": 1}, {"id": cid, "rank": rank_, "explored": rank_, "p": p}],
        "clicks": [{"id": cid, "rank": rank_}] if clicked else [],
        "grep_after": grep,
    }


def test_samples_read_the_chance_the_explorer_logged_and_a_grep_after_is_no_reward():
    labels = [label(4, 0.01, True), label(5, 0.01, True, grep=True), {"results": [{"id": "x", "rank": 1}]}]
    assert rank.explore_samples(labels) == [(1.0, 0.01, 4), (0.0, 0.01, 5)]
    marked = explore.MARK.format(rank=4, p=0.0125, ref="n1")
    assert explore.marked(marked) == (4, 0.0125, "n1")


def test_clipped_ips_caps_a_rare_draw_and_its_weights_follow_the_inverse_chance():
    rare = [(1.0, 1e-6, 4)] + [(0.0, 0.05, 4)] * 9
    clipped = rank.clipped_ips(rare, clip=0.02)
    assert clipped["clipped"] == 1 and clipped["n"] == 10
    assert clipped["ips"] == pytest.approx(50.0 / 10)
    assert 0 < clipped["snips"] < 1 and clipped["ess"] < 10
    assert rank.clipped_ips([])["ips"] is None


def test_ips_is_unbiased_for_the_chance_when_nothing_is_clipped():
    rng = random.Random(1)
    true = 0.3
    samples = []
    for _ in range(20000):
        p = rng.choice((0.05, 0.1, 0.2))
        if rng.random() < p:
            samples.append((1.0 if rng.random() < true else 0.0, p, 4))
    assert rank.clipped_ips(samples, clip=0.01)["snips"] == pytest.approx(true, abs=0.03)


def series(rng, n, hit, tokens, ms):
    hits = [1.0 if rng.random() < hit else 0.0 for _ in range(n)]
    return {
        "hit@5": hits,
        "recall@5": list(hits),
        "tokens_per_file": [rng.gauss(tokens, 20) for _ in range(n)],
        "p95_ms": [abs(rng.gauss(ms, 4)) for _ in range(n)],
    }


def paired(base, hit_gain=0.0, token_gain=0.0, ms_gain=0.0, seed=2):
    rng = random.Random(seed)
    out = {k: list(v) for k, v in base.items()}
    for i in range(len(out["hit@5"])):
        if hit_gain > 0 and out["hit@5"][i] == 0 and rng.random() < hit_gain:
            out["hit@5"][i] = out["recall@5"][i] = 1.0
        if hit_gain < 0 and out["hit@5"][i] == 1 and rng.random() < -hit_gain:
            out["hit@5"][i] = out["recall@5"][i] = 0.0
        out["tokens_per_file"][i] -= token_gain
        out["p95_ms"][i] -= ms_gain
    return out


def test_a_candidate_better_on_one_axis_and_no_worse_on_the_others_is_chosen():
    base = series(random.Random(0), 200, 0.6, 400, 20)
    runs = {"now": base, "better": paired(base, hit_gain=0.5), "same": paired(base)}
    found = opt.pareto_select("now", runs, samples=400)
    assert found["choice"] == "better" and found["changed"]
    assert "better" in found["front"] and found["rejected"] == {}


def test_a_candidate_that_degrades_any_axis_beyond_the_noise_is_never_applied():
    base = series(random.Random(0), 200, 0.6, 400, 20)
    runs = {"now": base, "fast": paired(base, hit_gain=-0.4, token_gain=60, ms_gain=8)}
    found = opt.pareto_select("now", runs, samples=400)
    assert found["choice"] == "now" and not found["changed"]
    assert "hit@5" in found["rejected"]["fast"]


def test_a_difference_inside_the_noise_keeps_the_current_configuration():
    base = series(random.Random(3), 60, 0.6, 400, 20)
    runs = {"now": base, "twin": paired(base, hit_gain=0.02, seed=5)}
    assert opt.pareto_select("now", runs, samples=400)["choice"] == "now"


def test_the_bootstrap_is_paired_and_seeded_and_refuses_other_questions():
    base = series(random.Random(0), 50, 0.5, 300, 15)
    other = paired(base, token_gain=10)
    first = opt.paired_bootstrap(base, other, samples=100)
    assert first == opt.paired_bootstrap(base, other, samples=100)
    assert first["tokens_per_file"]["better"] == 1.0 and first["tokens_per_file"]["delta"] > 0
    short = {k: v[:10] for k, v in other.items()}
    with pytest.raises(ValueError):
        opt.paired_bootstrap(base, short)


def _proposal(weight: float = 2.0) -> dict:
    return {
        "weight": weight,
        "changed": True,
        "tried": {},
        "reason": "hit@5 on the tune split 70% at 2 against 60% at 1",
    }


def _holdout(base: dict, **moved) -> dict:
    return {"ids": [f"q{i}" for i in range(len(base["hit@5"]))], **paired(base, **moved)}


def test_the_loop_keeps_the_current_weight_when_the_candidate_is_worse_on_an_axis_beyond_noise():
    base = series(random.Random(0), 200, 0.6, 400, 20)
    runs = {
        "1": {"ids": [f"q{i}" for i in range(200)], **base},
        "2": _holdout(base, hit_gain=-0.4, token_gain=60, ms_gain=8),
    }
    kept = opt.gate_weight(_proposal(), runs, 1.0)
    assert kept["changed"] is False and kept["weight"] == 1.0
    assert "hit@5" in kept["pareto"]["rejected"]["2"] and "stays" in kept["reason"]


def test_the_loop_applies_the_weight_when_it_dominates_on_the_holdout():
    base = series(random.Random(0), 200, 0.6, 400, 20)
    runs = {"1": {"ids": [f"q{i}" for i in range(200)], **base}, "2": _holdout(base, hit_gain=0.5)}
    moved = opt.gate_weight(_proposal(), runs, 1.0)
    assert moved["changed"] is True and moved["weight"] == 2.0
    assert moved["pareto"]["choice"] == "2"


def test_the_loop_keeps_the_weight_without_a_paired_holdout_or_when_nothing_was_proposed():
    base = series(random.Random(0), 50, 0.6, 400, 20)
    here = {"ids": [f"q{i}" for i in range(50)], **base}
    other = {**_holdout(base, hit_gain=0.5), "ids": [f"z{i}" for i in range(50)]}
    assert opt.gate_weight(_proposal(), {"1": here, "2": other}, 1.0)["changed"] is False
    assert opt.gate_weight(_proposal(), None, 1.0)["changed"] is False
    idle = {"weight": 1.0, "changed": False, "tried": {}, "reason": "no weight is better"}
    assert opt.gate_weight(idle, None, 1.0) == {**idle, "pareto": None}


def test_the_eval_returns_per_question_series_of_a_method_in_question_order():
    from types import SimpleNamespace as NS

    from evo_agents.hub.kg.eval import health as kg_health_eval

    def outcome(qid, ranks, tokens, ms, skipped=None):
        within = [r for r in ranks if r is not None and r <= 5]
        return NS(
            question=NS(id=qid),
            skipped=skipped,
            hit=lambda k, w=within: bool(w),
            recall=lambda k, w=within, all_ranks=tuple(ranks): len(w) / len(all_ranks),
            tokens=tokens,
            ms=ms,
        )

    got = kg_health_eval.question_series(
        [outcome("a", [1, 2], 100, 5.0), outcome("b", [1, None], 80, 7.5), outcome("c", [2], 1, 1.0, skipped="x")]
    )
    assert got == {
        "ids": ["a", "b"],
        "hit@5": [1.0, 1.0],
        "tokens_per_file": [100.0, 80.0],
        "recall@5": [1.0, 0.5],
        "p95_ms": [5.0, 7.5],
    }


def _config(recall: float, tokens: float, n: int = 40, **extra) -> dict:
    return {
        "ids": [f"q{i}" for i in range(n)],
        "hit@5": [1.0] * n,
        "recall@5": [recall] * n,
        "tokens_per_file": [tokens] * n,
        "p95_ms": [10.0] * n,
        **extra,
    }


def _gate(a: dict, b: dict) -> dict:
    return opt.gate_weight(_proposal(), {"1": a, "2": b}, 1.0)


def test_a_candidate_that_loses_a_file_is_rejected_even_when_it_costs_fewer_raw_tokens():
    kept = _gate(_config(1.0, 100.0), _config(0.5, 80.0))
    assert kept["changed"] is False and kept["weight"] == 1.0
    assert "tokens_per_file" in kept["pareto"]["rejected"]["2"]


def test_a_candidate_that_finds_every_file_for_fewer_tokens_is_accepted_and_a_tie_keeps_the_current():
    moved = _gate(_config(1.0, 100.0), _config(1.0, 80.0))
    assert moved["changed"] is True and moved["weight"] == 2.0
    assert _gate(_config(1.0, 100.0), _config(1.0, 100.0))["changed"] is False


def test_the_ratio_is_taken_over_the_resample_not_per_question():
    base = _config(1.0, 100.0, n=4)
    other = {
        **_config(1.0, 100.0, n=4),
        "recall@5": [1.0, 1.0, 1.0, 0.0],
        "tokens_per_file": [100.0, 100.0, 100.0, 10.0],
    }
    got = opt.paired_bootstrap(base, other, samples=50)["tokens_per_file"]
    assert got["delta"] == pytest.approx(100.0 - 310.0 / 3, abs=1e-3)


@pytest.mark.parametrize(
    "broken",
    [
        {"ids": [f"z{i}" for i in range(40)]},
        {"recall@5": None},
        {"recall@5": [0.0] * 40},
        {"recall@5": [1.0] * 39},
        {"recall@5": [float("nan")] * 40},
    ],
)
def test_a_candidate_without_usable_recall_or_ids_keeps_the_current_weight_with_a_reason(broken):
    other = {k: v for k, v in {**_config(1.0, 80.0), **broken}.items() if v is not None}
    kept = _gate(_config(1.0, 100.0), other)
    assert kept["changed"] is False and kept["weight"] == 1.0 and kept["pareto"] is None
    assert "stays" in kept["reason"]


def test_the_current_weight_without_recall_keeps_the_weight():
    base = {k: v for k, v in _config(1.0, 100.0).items() if k != "recall@5"}
    kept = _gate(base, _config(1.0, 80.0))
    assert kept["changed"] is False and "recall@5" in kept["reason"]
