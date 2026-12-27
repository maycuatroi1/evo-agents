"""The numbers and gates of the KG optimize loop, without the database."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence

NOISE_FLOOR_POINTS = 1.0
TOKEN_NOISE_FLOOR = 0.05
NOISE_SIGMAS = 2.0
SEMANTIC_GAIN_POINTS = 5.0
SEMANTIC_P95_MS = 1000.0
WEIGHTS = (0.0, 0.5, 1.0, 2.0)
MIN_TUNE_QUESTIONS = 30
MIN_NEW_LABELS = 20

BOOTSTRAP_SAMPLES = 1000
BOOTSTRAP_CONFIDENCE = 0.95
AXES = (("hit@5", True, "mean"), ("tokens_per_file", False, "ratio"), ("p95_ms", False, "p95"))
RECALL_KEY = "recall@5"

ON, OFF, KEEP, UNAVAILABLE = "on", "off", "keep", "unavailable"


def figures(row: Mapping | None) -> dict | None:
    if not isinstance(row, Mapping) or not isinstance(row.get("n"), int) or row["n"] <= 0:
        return None

    def number(key: str, scale: float = 1.0) -> float | None:
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return round(float(value) * scale, 4)

    slow = row.get("slow")
    counted = isinstance(slow, int) and not isinstance(slow, bool) and slow >= 0 and number("slow_ms") is not None
    return {
        "n": row["n"],
        "hit@5": number("hit@5", 100.0),
        "tokens_per_hit": number("tokens_per_hit"),
        "tokens_per_file": number("tokens_per_file"),
        "p95_ms": number("p95_ms"),
        **({"slow": slow, "slow_ms": number("slow_ms")} if counted else {}),
    }


def hit_noise(found: Mapping) -> float:
    n, hit = found.get("n") or 0, found.get("hit@5")
    if not n or hit is None:
        return NOISE_FLOOR_POINTS
    p = min(max(hit / 100.0, 0.0), 1.0)
    return round(max(NOISE_FLOOR_POINTS, NOISE_SIGMAS * 100.0 * math.sqrt(p * (1 - p) / n)), 2)


def token_noise(found: Mapping) -> float:
    n, hit = found.get("n") or 0, found.get("hit@5")
    if not n or not hit:
        return TOKEN_NOISE_FLOOR
    p = min(max(hit / 100.0, 1e-9), 1.0)
    return round(max(TOKEN_NOISE_FLOOR, NOISE_SIGMAS * math.sqrt((1 - p) / (p * n))), 4)


def regressions(before: Mapping | None, after: Mapping | None) -> list[str]:
    if not before or not after:
        return []
    found = []
    hit_b, hit_a = before.get("hit@5"), after.get("hit@5")
    if hit_b is not None and hit_a is not None:
        noise = hit_noise(before)
        if hit_a < hit_b - noise:
            found.append(f"hit@5 fell from {hit_b:g}% to {hit_a:g}%, beyond the noise of {noise:g} points")
    tok_b, tok_a = before.get("tokens_per_hit"), after.get("tokens_per_hit")
    if tok_b and tok_a is not None:
        share = token_noise(before)
        if tok_a > tok_b * (1 + share):
            found.append(
                f"tokens per hit rose from {tok_b:g} to {tok_a:g}, beyond the noise of {round(share * 100, 1):g}%"
            )
    return found


def semantic_gate(words: Mapping | None, meaning: Mapping | None, mode: str, why: str | None = None) -> dict:
    shown = {"words": dict(words) if words else None, "meaning": dict(meaning) if meaning else None}
    if not words or not meaning:
        reason = why or "the holdout could not be asked by meaning"
        return {"decision": UNAVAILABLE, "mode": mode, "reason": reason, "gain": None, **shown}
    hit_w, hit_m = words.get("hit@5"), meaning.get("hit@5")
    if hit_w is None or hit_m is None:
        return {"decision": UNAVAILABLE, "mode": mode, "reason": "the holdout has no hit@5", "gain": None, **shown}
    gain = round(hit_m - hit_w, 2)
    failed = []
    if gain < SEMANTIC_GAIN_POINTS:
        failed.append(f"hit@5 {hit_m:g}% against {hit_w:g}% by words, {gain:+g} points of the {SEMANTIC_GAIN_POINTS:g}")
    tok_w, tok_m = words.get("tokens_per_file"), meaning.get("tokens_per_file")
    if tok_w is not None and tok_m is not None and tok_m > tok_w:
        failed.append(f"tokens per answer file {tok_m:g} against {tok_w:g}")
    p95 = meaning.get("p95_ms")
    if p95 is None or p95 >= SEMANTIC_P95_MS:
        failed.append(f"p95 {p95:g} ms, not under {SEMANTIC_P95_MS:g}" if p95 is not None else "no p95")
    if not failed:
        reason = f"hit@5 {hit_m:g}% against {hit_w:g}% by words ({gain:+g} points), p95 {p95:g} ms"
        return {"decision": ON, "mode": "on", "reason": reason, "gain": gain, **shown}
    decision, to = (OFF, "index") if mode == "on" else (KEEP, mode)
    return {"decision": decision, "mode": to, "reason": "; ".join(failed), "gain": gain, **shown}


def best_weight(tuned: Mapping[str, Mapping | None], current: float, new_labels: int) -> dict:
    tried = {key: (found or {}).get("hit@5") for key, found in tuned.items()}
    kept = {"weight": current, "changed": False, "tried": tried}
    if new_labels < MIN_NEW_LABELS:
        return {**kept, "reason": f"{new_labels} new labels, fewer than {MIN_NEW_LABELS}: the weight stays"}
    rows = [(float(key), found) for key, found in tuned.items() if found and found.get("hit@5") is not None]
    if not rows or min(found["n"] for _, found in rows) < MIN_TUNE_QUESTIONS:
        return {**kept, "reason": f"fewer than {MIN_TUNE_QUESTIONS} tune questions: the weight stays"}
    now = next((found for weight, found in rows if math.isclose(weight, current)), None)
    weight, best = max(rows, key=lambda item: (item[1]["hit@5"], -(item[1].get("tokens_per_hit") or 0.0)))
    if now is None or math.isclose(weight, current) or best["hit@5"] - now["hit@5"] < hit_noise(now):
        return {**kept, "reason": f"no weight ranks the tune split better than {current:g} beyond the noise"}
    reason = f"hit@5 on the tune split {best['hit@5']:g}% at {weight:g} against {now['hit@5']:g}% at {current:g}"
    return {"weight": weight, "changed": True, "tried": tried, "reason": reason}


def gate_weight(proposal: Mapping, runs: Mapping[str, Mapping | None] | None, current: float) -> dict:
    if not proposal.get("changed"):
        return {**proposal, "pareto": None}
    stay = {**proposal, "weight": current, "changed": False}
    key, now = f"{proposal['weight']:g}", f"{current:g}"
    series = {k: v for k, v in (runs or {}).items() if v and k in (key, now)}
    if key not in series or now not in series or series[key].get("ids") != series[now].get("ids"):
        return {**stay, "reason": "the holdout was not measured for both weights: the weight stays", "pareto": None}
    axes = {k: {a: v[a] for a in (*(a for a, _, _ in AXES), RECALL_KEY, "ids") if a in v} for k, v in series.items()}
    try:
        chosen = pareto_select(now, axes)
    except ValueError as exc:
        return {**stay, "reason": f"the holdout cannot pair both weights ({exc}): the weight stays", "pareto": None}
    verdict = {"choice": chosen["choice"], "front": chosen["front"], "rejected": chosen["rejected"]}
    if chosen["choice"] == key:
        return {**proposal, "pareto": verdict}
    why = chosen["rejected"].get(key) or "not better on any axis beyond the noise"
    return {
        **stay,
        "reason": f"{proposal['reason']}, but on the holdout {key} is {why}: {current:g} stays",
        "pareto": verdict,
    }


def _statistic(kind: str, values: Sequence[float], recall: Sequence[float] | None = None) -> float:
    if kind == "p95":
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]
    if kind == "ratio":
        found = sum(recall or ())
        return sum(values) / found if found > 0 else math.inf
    return sum(values) / len(values)


def _check_series(name: str, series: Mapping[str, Sequence[float]], axes, size: int) -> None:
    keys = [key for key, _, _ in axes]
    if any(kind == "ratio" for _, _, kind in axes):
        keys.append(RECALL_KEY)
    for key in keys:
        values = series.get(key)
        if values is None:
            raise ValueError(f"{name} has no {key} per question")
        if len(values) != size:
            raise ValueError("the configurations must be measured on the same questions")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
            raise ValueError(f"{name} has a {key} that is not a number")
    if RECALL_KEY in keys and any(not 0 <= v <= 1 for v in series[RECALL_KEY]):
        raise ValueError(f"{name} has a {RECALL_KEY} outside 0 to 1")


def paired_bootstrap(
    base: Mapping[str, Sequence[float]],
    other: Mapping[str, Sequence[float]],
    samples: int = BOOTSTRAP_SAMPLES,
    seed: int = 0,
) -> dict[str, dict]:
    rng = random.Random(seed)
    axes = [(key, up, kind) for key, up, kind in AXES if key in base and key in other]
    size = len(next(iter(base.values()))) if base else 0
    if not size or base.get("ids") != other.get("ids"):
        raise ValueError("the configurations must be measured on the same questions")
    _check_series("the current configuration", base, axes, size)
    _check_series("the candidate", other, axes, size)
    for name, series in (("the current configuration", base), ("the candidate", other)):
        if any(kind == "ratio" for _, _, kind in axes) and sum(series[RECALL_KEY]) <= 0:
            raise ValueError(f"{name} found no answer file, so its tokens per file is undefined")
    sign = {key: 1.0 if up else -1.0 for key, up, _ in axes}
    wins = {key: [0, 0] for key, _, _ in axes}

    def stat(series, kind: str, key: str, pick: Sequence[int] | None) -> float:
        rows = range(size) if pick is None else pick
        recall = [series[RECALL_KEY][i] for i in rows] if kind == "ratio" else None
        return _statistic(kind, [series[key][i] for i in rows], recall)

    for _ in range(samples):
        pick = [rng.randrange(size) for _ in range(size)]
        for key, _, kind in axes:
            diff = sign[key] * (stat(other, kind, key, pick) - stat(base, kind, key, pick))
            wins[key][0] += diff < 0
            wins[key][1] += diff > 0
    return {
        key: {
            "delta": round(sign[key] * (stat(other, kind, key, None) - stat(base, kind, key, None)), 4),
            "worse": wins[key][0] / samples,
            "better": wins[key][1] / samples,
        }
        for key, _, kind in axes
    }


def _dominates(a: Mapping[str, float], b: Mapping[str, float]) -> bool:
    return all(a[k] >= b[k] for k in a) and any(a[k] > b[k] for k in a)


def pareto_select(
    current: str,
    runs: Mapping[str, Mapping[str, Sequence[float]]],
    samples: int = BOOTSTRAP_SAMPLES,
    confidence: float = BOOTSTRAP_CONFIDENCE,
    seed: int = 0,
) -> dict:
    if current not in runs:
        raise KeyError(current)
    axes = {
        name: paired_bootstrap(runs[current], series, samples, seed) for name, series in runs.items() if name != current
    }
    rejected = {}
    for name, result in axes.items():
        bad = [key for key, found in result.items() if found["worse"] >= confidence]
        if bad:
            rejected[name] = "worse beyond the noise on " + ", ".join(bad)
    left = [name for name in axes if name not in rejected]
    points = {n: {k: v["delta"] for k, v in axes[n].items()} for n in left} | {current: {k: 0.0 for k, _, _ in AXES}}
    front = sorted(n for n in points if not any(_dominates(points[m], points[n]) for m in points if m != n))
    gains = {n: max(axes[n][k]["better"] for k in axes[n]) for n in front if n != current}
    best = max(
        (n for n in gains if gains[n] >= confidence),
        key=lambda n: (gains[n], sum(points[n].values()), n),
        default=current,
    )
    return {"choice": best, "changed": best != current, "front": front, "rejected": rejected, "axes": axes}


def _figure_text(found: Mapping | None) -> str:
    if not found:
        return "not measured"
    parts = [f"hit@5 {found.get('hit@5')}%", f"tokens per hit {found.get('tokens_per_hit')}"]
    parts += [f"tokens per answer file {found.get('tokens_per_file')}", f"p95 {found.get('p95_ms')} ms"]
    slow, at = found.get("slow"), found.get("slow_ms")
    if isinstance(slow, int) and not isinstance(slow, bool) and isinstance(at, (int, float)):
        parts.append(f"{slow}/{found.get('n')} at >= {at:g} ms")
    return ", ".join(parts) + f" ({found.get('n')} questions)"


def summary(project: str, body: Mapping, state: str) -> str:
    before = (body.get("before") or {}).get("holdout")
    after = (body.get("after") or {}).get("holdout")
    if state == "reverted":
        ended = "reverted after a regression"
    elif state == "failed":
        ended = "failed"
    elif state in ("measuring", "running", "after"):
        ended = f"in flight ({state})"
    elif body.get("regressions"):
        ended = "measured, with a regression for the Curator to judge"
    else:
        ended = "measured"
    hits = ""
    if before and after:
        hits = f": hit@5 {before.get('hit@5')}% to {after.get('hit@5')}%"
    return f"KG optimize of {project} {ended}{hits}"


def report_text(project: str, run_id: int, body: Mapping, state: str) -> str:
    before, after = body.get("before") or {}, body.get("after") or {}
    lines = [f"**{summary(project, body, state)}** (KG optimize run #{run_id}).", ""]
    lines.append(f"- Before (build {before.get('build_id')}): {_figure_text(before.get('holdout'))}.")
    lines.append(f"- After (build {after.get('build_id')}): {_figure_text(after.get('holdout'))}.")
    review_b, review_a = before.get("review_open"), after.get("review_open")
    if review_b is not None or review_a is not None:
        lines.append(f"- Open review items: {review_b} before, {review_a} after.")
    coverage = before.get("coverage")
    if isinstance(coverage, Mapping) and coverage:
        lines.append("- Coverage: " + ", ".join(f"{key} {value}" for key, value in sorted(coverage.items())) + ".")
    sessions = before.get("sessions") or {}
    lines.append(
        f"- Real sessions: click_rate {sessions.get('click_rate')}, {sessions.get('searches', 0)} searches, "
        f"{sessions.get('new_labels', 0)} new labels."
    )
    explored = sessions.get("explore") or {}
    if explored.get("n"):
        lines.append(
            f"- Exploration (5% channel), clipped IPS: {explored['n']} explored searches, reward {explored['snips']} "
            f"(effective sample {explored['ess']}), by rank {explored.get('ranks')}."
        )
    gate = body.get("semantic") or {}
    if gate:
        lines.append(
            f"- Search by meaning: {gate.get('decision')} (mode {gate.get('mode')}): {gate.get('reason')}. "
            f"By words: {_figure_text(gate.get('words'))}; by meaning: {_figure_text(gate.get('meaning'))}."
        )
    asked = body.get("asked") or {}
    if asked:
        lines.append(f"- Asked column weight {asked.get('weight')}: {asked.get('reason')}.")
    decisions = body.get("decisions") or {}
    numbers = decisions.get("numbers") or []
    shown = ", ".join(f"#{n}" for n in numbers) or "none"
    lines.append(f"- Graph decisions applied: {len(numbers)} ({shown}); {decisions.get('why') or 'review queue'}.")
    pulls = body.get("pulls") or []
    if pulls:
        listed = "; ".join(
            f"{item.get('repo')} {item.get('pr_url') or item.get('branch')}: {item.get('state')}" for item in pulls
        )
        lines.append(f"- Code changes: {listed}.")
    else:
        lines.append("- Code changes: none.")
    regressed = body.get("regressions") or []
    if regressed:
        lines.append("- Regression: " + "; ".join(regressed) + ".")
    lines.append(
        "- Nothing was undone: the figures go to the next kg_init run of the project, which decides to keep or to "
        "revert (the previous asked weight was "
        f"{asked.get('previous', 'not recorded')}; search by meaning is {gate.get('previous', 'unchanged')})."
    )
    notes = body.get("notes") or []
    if notes:
        lines.append("- Notes: " + "; ".join(str(note) for note in notes) + ".")
    lines.append("- Rerank by Jev: off; the loop never turns it on.")
    return "\n".join(lines)


def handover(body: Mapping) -> dict:
    before, after = body.get("before") or {}, body.get("after") or {}
    asked, gate = body.get("asked") or {}, body.get("semantic") or {}
    return {
        "before": before.get("holdout"),
        "after": after.get("holdout"),
        "regressions": list(body.get("regressions") or []),
        "asked_weight": {"now": asked.get("weight"), "previous": asked.get("previous")},
        "semantic": {"mode": gate.get("previous"), "advice": gate.get("mode"), "reason": gate.get("reason")},
        "decisions": (body.get("decisions") or {}).get("numbers") or [],
        "pulls": [item.get("pr_url") or item.get("branch") for item in body.get("pulls") or []],
    }


def prompt_lines(run_id: int, body: Mapping) -> list[str]:
    before = body.get("before") or {}
    gate = body.get("semantic") or {}
    asked = body.get("asked") or {}
    return [
        "",
        f"# KG optimize run #{run_id}",
        "The hub measured the project's knowledge graph before this run; after it ends, the hub applies the fixes of "
        "the review queue as graph decisions (origin kg-optimize), rebuilds the graph and measures again. It undoes "
        "nothing and changes no mode of search by meaning: the next kg_init run gets both measures and decides.",
        f"- Holdout before (build {before.get('build_id')}): {_figure_text(before.get('holdout'))}.",
        f"- Open review items: {before.get('review_open')}; real sessions: {before.get('sessions')}.",
        f"- Search by meaning: {gate.get('decision')}: {gate.get('reason')}.",
        f"- Asked column weight: {asked.get('weight')}: {asked.get('reason')}.",
        "Look through the kg_health lens first: find what makes kg_search miss or spend tokens on the holdout and in "
        "real sessions, and propose fixes of the KG code (evo_agents/kg, the hub's kg build) with evidence. Do not "
        "turn on Jev's rerank. A fix that touches a protected path stays an open pull request.",
    ]
