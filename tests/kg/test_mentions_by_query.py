from evo_agents.kg.search import MENTIONS_PER_HIT, with_mentions
from evo_agents.kg.visibility import Visibility


class Store:
    def __init__(self, targets, crowd=None):
        self.targets = targets
        self.crowd = crowd or {}

    def edges_of(self, node_id, direction, limit, rel):
        return [{"rel": "mentions", "dst": t, "label": ("x",)} for t in self.targets]

    def nodes(self, ids):
        return {i: {"id": i, "kind": "File", "name": i.rsplit("/", 1)[-1]} for i in ids}

    def degree(self, node_id):
        return self.crowd.get(node_id, 1)


STEP = {"id": "plan:step", "kind": "PlanStep", "name": "step"}
FILES = [f"repo:src/file{i}.py" for i in range(5)] + ["repo:src/ledger_outcomes.py"]


def run(store, query):
    out, via = with_mentions(store, [STEP], 10, Visibility.everything(), None, query)
    return [n["id"] for n in out[1:]]


def test_the_sixth_mentioned_file_is_listed_when_the_query_names_it(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    found = run(Store(FILES), "ledger outcomes")
    assert FILES[5] in found
    assert len(found) == MENTIONS_PER_HIT


def test_without_a_matching_word_the_first_mentions_keep_edge_order(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    assert run(Store(FILES), "unrelated") == FILES[:MENTIONS_PER_HIT]
    assert run(Store(FILES), "") == FILES[:MENTIONS_PER_HIT]


def test_a_target_mentioned_by_many_steps_sorts_last_among_ties(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    crowd = {f: 50 for f in FILES[:4]}
    found = run(Store(FILES, crowd), "src")
    assert found == FILES[4:] + FILES[:2]
