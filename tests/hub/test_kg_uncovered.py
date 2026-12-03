"""The facet flags the kg_search whose header names uncovered words (``UNCOVERED_MARK``), the trail splits the chains a
grep followed by it, and the nightly retrieval figure adds the split up (plan kg-sql-schema-coverage-lift, a7)."""

from evo_agents.hub.kg.eval.coverage import retrieval
from evo_agents.hub.sessions.facets.core import KgTrail
from evo_agents.kg.refs import UNCOVERED_MARK

FOUND = (
    "2 results, label internal,U\n[app:app/queue.py::Queue.claim] Symbol 'Queue.claim'\n[app:docs/queue.md#claiming]"
)
UNCOVERED = f"{UNCOVERED_MARK} lease, label internal,U\n[app:app/queue.py::Queue.claim] Symbol 'Queue.claim'"


def chain(trail: KgTrail, text: str, then_grep: bool) -> None:
    trail.called("c", "kg_search", {"query": "claim a job"})
    trail.result("kg_search", text, "c")
    trail.step(None, then_grep)  # a call that is not the graph's ends the chain; a grep right after marks it


def test_a_chain_is_uncovered_when_one_search_in_it_named_words_and_a_grep_follows_by_kind():
    trail = KgTrail()
    chain(trail, UNCOVERED, True)
    chain(trail, FOUND, True)
    chain(trail, FOUND, False)
    body = trail.body()
    assert (body["chains"], body["chains_uncovered"], body["chains_covered"]) == (3, 1, 2)
    assert (body["grep_after"], body["grep_after_uncovered"], body["grep_after_covered"]) == (2, 1, 1)
    assert [label["uncovered"] for label in trail.label_bodies()] == [True, False, False]


def test_the_figure_adds_the_split_and_its_rates_up_and_a_facet_before_it_counts_in_neither():
    trail = KgTrail()
    chain(trail, UNCOVERED, True)
    chain(trail, FOUND, False)
    older = {"calls": 2, "chains": 4, "grep_after": 4}
    figure = retrieval([("session:a", trail.body()), ("session:b", older)])
    assert (figure["chains"], figure["grep_after"]) == (6, 5)
    assert (figure["grep_after_uncovered"], figure["grep_after_covered"]) == (1, 0)
    assert (figure["grep_after_uncovered_rate"], figure["grep_after_covered_rate"]) == (1.0, 0.0)
