"""The health of a project's knowledge graph as the hub reads it beyond the files: what the facets of sessions and runs
say agents got from the graph (``retrieval``), how long the graph lags the default branch (``lag_hours``), and the
metrics ``evo_agents.hub.curator.ledger`` reads (METRICS) from the night's figures (``kg_health``), among them the open items
of each rule of the review queue (``kg_review_<rule>``, ``evo_agents.kg.views.review``). What a build covers and its
files against the default branch are computed on the files alone, in ``evo_agents.kg.health``; ``evo_agents.hub
.server.kg.service.health`` measures the graph with both. Pure functions over JSON values, no database.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime

from evo_agents.hub.sessions.facets.core import KG_LOOKUPS
from evo_agents.infra.times import instant
from evo_agents.kg.health import SAMPLES, positive_int, ratio
from evo_agents.kg.review import ONTOLOGY_RULES

RETRIEVAL_KEYS = ("calls", "lookups", "empty", "searches", "fallbacks", "edited", "in_results", "in_top")
LABEL_KEYS = (
    "chains",
    "grep_after",
    "queries",
    "clicked",
    "chains_uncovered",
    "chains_covered",
    "grep_after_uncovered",
    "grep_after_covered",
)  # of the facets' kg since FACET_VERSION 3


def lag_hours(oldest_unread: str | None, now: datetime) -> float | None:
    """Hours from the oldest commit of the default branch the graph has not read (its committer time, ISO 8601) to
    ``now``; None when that time does not read."""
    when = instant(oldest_unread) if isinstance(oldest_unread, str) else None
    if when is None or when.tzinfo is None:
        return None
    return round(max((now - when).total_seconds(), 0.0) / 3600, 2)


# What agents got from the graph


def _lookups(kg: Mapping) -> int:
    return sum(
        positive_int(item.get("calls"))
        for item in kg.get("tools") or []
        if isinstance(item, Mapping) and item.get("tool") in KG_LOOKUPS
    )


def percentile(values: list[int], share: float) -> int:
    """The nearest-rank percentile ``share`` (0.5, 0.9) of ``values``; 0 for none."""
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)) - 1, 0)]


def _spread(values: list[int]) -> dict:
    return {"p50": percentile(values, 0.5), "p90": percentile(values, 0.9)}


def retrieval(bodies: Iterable[tuple[str, Mapping | None]]) -> dict:
    """What the facets' ``kg`` (``evo_agents.hub.sessions.facets.core.KgTrail``) of sessions and runs add up to, each given with the
    evidence that names it (``session:ID``, ``run:ID:SEQ``): those that called the graph, its calls and lookups, the
    lookups that came back empty, the searches after a call and the first after an empty one (a fall back to grep),
    the files edited after the first lookup, those a result named and those among its top 5; the shares of empty
    lookups, of empty ones followed by a search, and of edited files in the top 5; ``misses``, the edited files
    outside it; and the evidence of those with the most empty lookups and fall backs.

    From the facets of version 3 on: ``tokens_per_lookup``, the p50 and p90 of the tokens of one lookup's result;
    ``tokens_to_answer`` and ``lookups_to_answer``, of the sessions and runs that read or edited a file a result named
    (``answered``), the p50 and p90 of the tokens and the lookups until the first such read; ``chains``, the runs of
    lookups with no other call between them, ``grep_after`` those a grep, rg or find followed right away, and
    ``grep_after_rate`` their share; ``queries``, the kg_search calls with a result, ``clicked`` those with a file of
    their results read or edited within ``facets.KG_WINDOW`` calls, ``click_rate`` their share, and ``click_ranks``,
    per rank, the searches whose best clicked result had it.

    ``grep_after_uncovered`` and ``grep_after_covered``: the chains a grep followed right away, split by whether a
    kg_search of the chain named words no shown result holds (``chains_uncovered``, ``chains_covered`` count each kind;
    a facet made before the split counts in neither), and their rates ``grep_after_uncovered_rate`` and
    ``grep_after_covered_rate``."""
    sums = dict.fromkeys(RETRIEVAL_KEYS, 0)
    more = dict.fromkeys(LABEL_KEYS, 0)
    used, worst = 0, []
    tokens: list[int] = []
    answers: list[tuple[int, int]] = []
    ranks: dict[int, int] = {}
    for evidence, kg in bodies:
        if not isinstance(kg, Mapping) or not positive_int(kg.get("calls")):
            continue
        used += 1
        found = {key: positive_int(kg.get(key)) for key in RETRIEVAL_KEYS if key != "lookups"} | {
            "lookups": _lookups(kg)
        }
        for key in RETRIEVAL_KEYS:
            sums[key] += found[key]
        for key in LABEL_KEYS:
            more[key] += positive_int(kg.get(key))
        tokens.extend(positive_int(n) for n in kg.get("lookup_tokens") or [] if not isinstance(n, bool))
        answer = kg.get("answer")
        if isinstance(answer, Mapping) and positive_int(answer.get("lookups")):
            answers.append((positive_int(answer.get("tokens")), positive_int(answer.get("lookups"))))
        clicks = kg.get("click_ranks")
        for rank, n in clicks.items() if isinstance(clicks, Mapping) else ():
            if str(rank).isdigit() and positive_int(n):
                ranks[int(rank)] = ranks.get(int(rank), 0) + positive_int(n)
        if found["empty"] or found["fallbacks"]:
            worst.append((-(found["empty"] + found["fallbacks"]), evidence))
    return {
        "used": used,
        **sums,
        "empty_rate": ratio(sums["empty"], sums["lookups"]),
        "fallback_rate": ratio(sums["fallbacks"], sums["empty"]),
        "in_top_rate": ratio(sums["in_top"], sums["edited"]),
        "misses": max(sums["edited"] - sums["in_top"], 0),
        "evidence": [evidence for _, evidence in sorted(worst)[:SAMPLES]],
        "tokens_per_lookup": _spread(tokens),
        "answered": len(answers),
        "tokens_to_answer": _spread([n for n, _ in answers]),
        "lookups_to_answer": _spread([n for _, n in answers]),
        **more,
        "grep_after_rate": ratio(more["grep_after"], more["chains"]),
        "grep_after_uncovered_rate": ratio(more["grep_after_uncovered"], more["chains_uncovered"]),
        "grep_after_covered_rate": ratio(more["grep_after_covered"], more["chains_covered"]),
        "click_rate": ratio(more["clicked"], more["queries"]),
        "click_ranks": {str(rank): ranks[rank] for rank in sorted(ranks)},
    }


# Metrics of the ledger


def behind(figure: Mapping | None) -> int:
    """The commits of the default branches the graph lacks, over its git sources (``kg_health.sources``)."""
    return sum(positive_int(item.get("behind")) for item in _sources(figure))


def files_off(figure: Mapping | None) -> int:
    """The files the graph lacks, holds stale or holds deleted, over its git sources."""
    return sum(positive_int(item.get(key)) for item in _sources(figure) for key in ("missing", "stale", "deleted"))


def _sources(figure: Mapping | None) -> list[Mapping]:
    sources = figure.get("sources") if isinstance(figure, Mapping) else None
    return [item for item in sources or [] if isinstance(item, Mapping)]


def _retrieved(figure: Mapping | None, key: str) -> int:
    found = figure.get("retrieval") if isinstance(figure, Mapping) else None
    return positive_int(found.get(key)) if isinstance(found, Mapping) else 0


def _figure(figure: Mapping | None) -> Mapping:
    found = figure.get("retrieval") if isinstance(figure, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def _spread_of(figure: Mapping | None, key: str, share: str) -> int:
    found = _figure(figure).get(key)
    return positive_int(found.get(share)) if isinstance(found, Mapping) else 0


def grep_after_percent(figure: Mapping | None) -> int:
    """Of the chains of kg lookups, the percent a grep, rg or find followed right away."""
    found = _figure(figure).get("grep_after_rate")
    return round(found * 100) if isinstance(found, (int, float)) and not isinstance(found, bool) else 0


def unclicked_percent(figure: Mapping | None) -> int:
    """Of the kg_search calls with a result, the percent whose result files the agent did not read or edit after."""
    found = _figure(figure)
    if not positive_int(found.get("queries")):
        return 0
    rate = found.get("click_rate")
    rate = rate if isinstance(rate, (int, float)) and not isinstance(rate, bool) else 0
    return max(100 - round(rate * 100), 0)


def review_open(figure: Mapping | None, rule: str) -> int:
    """The items of the review queue of ``rule`` open to the owner (``kg_health.review``)."""
    found = figure.get("review") if isinstance(figure, Mapping) else None
    counts = found.get("open") if isinstance(found, Mapping) else None
    return positive_int(counts.get(rule)) if isinstance(counts, Mapping) else 0


REVIEW_WORDS = {
    "dangling_mention": "documents and plans of the knowledge graph that mention code it does not hold",
    "unmentioned_document": "documents of the knowledge graph nothing mentions",
    "cluster_without_knowledge": "clusters of the knowledge graph with code and no document, plan, problem or claim",
    "possible_duplicate": "groups of nodes of the knowledge graph that may be duplicates",
    "ambiguous_match": "mentions and links of the knowledge graph that matched one of several nodes by name",
    "bulk_noise": "groups of images, generated files and repeated plan steps in the knowledge graph",
    "conflicting_claim": "pairs of claims two documents of the knowledge graph state differently",
    # the five rules of the ontology (wrong_endpoint, cardinality, cycle, duplicate_key, missing_prop) count as one
    "ontology": "edges, cycles and nodes of the knowledge graph that break a rule its ontology states",
}


def _review_metric(rule: str):
    if rule == "ontology":
        return lambda figure: sum(review_open(figure, one) for one in ONTOLOGY_RULES)
    return lambda figure: review_open(figure, rule)


# metric: (what it counts, how it reads from the night's ``kg_health``)
METRICS = {
    "kg_behind": ("commits of the default branches the knowledge graph has not read", behind),
    "kg_files_off": ("files the knowledge graph lacks, holds stale or holds after their deletion", files_off),
    "kg_empty": ("kg lookups that came back empty", lambda figure: _retrieved(figure, "empty")),
    "kg_fallbacks": ("searches right after an empty kg lookup", lambda figure: _retrieved(figure, "fallbacks")),
    "kg_misses": (
        "files agents edited after a kg lookup that its top 5 did not name",
        lambda figure: _retrieved(figure, "misses"),
    ),
    "kg_lookup_tokens_p50": (
        "tokens of the median kg lookup's result",
        lambda figure: _spread_of(figure, "tokens_per_lookup", "p50"),
    ),
    "kg_lookup_tokens_p90": (
        "tokens of the kg lookup result at the 90th percentile",
        lambda figure: _spread_of(figure, "tokens_per_lookup", "p90"),
    ),
    "kg_answer_tokens": (
        "tokens of kg results, at the median, before an agent read a file they named",
        lambda figure: _spread_of(figure, "tokens_to_answer", "p50"),
    ),
    "kg_grep_after": ("percent of chains of kg lookups a grep, rg or find followed right away", grep_after_percent),
    "kg_unclicked": ("percent of kg searches with results whose files the agent did not open", unclicked_percent),
}
METRICS.update(
    {f"kg_review_{rule}": (f"open review items: {REVIEW_WORDS[rule]}", _review_metric(rule)) for rule in REVIEW_WORDS}
)
REVIEW = frozenset(f"kg_review_{rule}" for rule in REVIEW_WORDS)  # open items of the review queue, per rule
# what agents get from a lookup: a size or a share, not a count that grows with the activity
RETRIEVAL_LEVELS = frozenset(
    {"kg_lookup_tokens_p50", "kg_lookup_tokens_p90", "kg_answer_tokens", "kg_grep_after", "kg_unclicked"}
)
LEVELS = frozenset({"kg_behind", "kg_files_off"}) | REVIEW | RETRIEVAL_LEVELS  # not counts of activity
