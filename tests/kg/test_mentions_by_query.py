from evo_agents.kg.search import MENTIONS_PER_HIT, with_mentions
from evo_agents.kg.visibility import Visibility


class Store:
    def __init__(self, targets):
        self.targets = targets

    def edges_of(self, node_id, direction, limit, rel):
        return [{"rel": "mentions", "dst": t, "label": ("x",)} for t in self.targets]

    def nodes(self, ids):
        return {i: {"id": i, "kind": "File", "name": i.rsplit("/", 1)[-1]} for i in ids}


STEP = {"id": "plan:step", "kind": "PlanStep", "name": "step"}
FILES = [f"repo:src/file{i}.py" for i in range(5)] + ["repo:src/ledger_outcomes.py"]


def run(query):
    out, via = with_mentions(Store(FILES), [STEP], 10, Visibility.everything(), None, query)
    return [n["id"] for n in out[1:]]


def test_the_sixth_mentioned_file_is_listed_when_the_query_names_it(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    found = run("ledger outcomes")
    assert FILES[5] in found
    assert len(found) == MENTIONS_PER_HIT


def test_without_a_matching_word_the_first_mentions_keep_edge_order(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    assert run("unrelated") == FILES[:MENTIONS_PER_HIT]
    assert run("") == FILES[:MENTIONS_PER_HIT]


def test_ties_keep_edge_order(monkeypatch):
    monkeypatch.setattr(Visibility, "seen", lambda self, x: True)
    assert run("src") == FILES[:MENTIONS_PER_HIT]
