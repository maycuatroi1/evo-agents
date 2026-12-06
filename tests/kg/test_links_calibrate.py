import pytest

from evo_agents.cli import main
from evo_agents.kg.entities import calibrate

np = pytest.importorskip("numpy")

NAMES = [f"concept {i}" for i in range(12)]
ALIASES = {n: f"{n} alias" for n in NAMES}


class MergeView:
    def __init__(self, nodes: list[dict], edges: list[dict]):
        self.nodes, self.edges = nodes, edges

    def node_dicts(self, kinds=(), *, node_id=None, prefix=None):
        return (n for n in self.nodes if prefix is None or n["id"].startswith(prefix))

    def edge_dicts(self, rels=()):
        return (e for e in self.edges if not rels or e["rel"] in rels)


def view_with_merges(undone: tuple[str, ...] = ()) -> MergeView:
    nodes = [
        {"id": f"entity:Concept:{n}", "kind": "Concept", "name": n, "props": {}} for n in NAMES + list(ALIASES.values())
    ]
    edges = [
        {
            "rel": "merged_from",
            "props": {"name": a, "with": n, "kind": "Concept", **({"undone": True} if n in undone else {})},
        }
        for n, a in ALIASES.items()
    ]
    return MergeView(nodes, edges)


def embed(texts):
    out = []
    for t in texts:
        base = t.removesuffix(" alias")
        v = np.zeros(len(NAMES) + 1)
        v[NAMES.index(base)] = 1.0
        if t.endswith(" alias"):
            v[-1] = 0.3
        out.append(v)
    return out


def test_thresholds_run_from_070_to_095_by_a_quarter_of_a_tenth():
    found = calibrate.thresholds()
    assert found[0] == 0.7 and found[-1] == 0.95 and len(found) == 11
    assert found[1] == 0.725


def test_the_true_pairs_are_the_merges_no_writer_undid():
    assert len(calibrate.merged_pairs(view_with_merges())) == 12
    assert len(calibrate.merged_pairs(view_with_merges(undone=(NAMES[0],)))) == 11


def test_decoys_are_no_true_pair_and_follow_the_seed():
    view = view_with_merges()
    true = calibrate.merged_pairs(view)
    one = calibrate.decoys(true, calibrate.entity_names(view), seed=1)
    assert one == calibrate.decoys(true, calibrate.entity_names(view), seed=1)
    assert one != calibrate.decoys(true, calibrate.entity_names(view), seed=2)
    assert set(one[0]).isdisjoint(set()) and not set(one[0]) & set(true) and not set(one[1]) & set(true)


def test_the_proposed_threshold_is_the_lowest_with_three_times_the_decoys():
    out = calibrate.calibrate(view_with_merges(), embed, seed=7)
    assert out["threshold"] == 0.7
    first = out["rows"][0]
    assert first["true"] == 1.0 and first["shuffled"] == 0.0 and first["random"] == 0.0
    assert out["source"].startswith("merged_from")
    assert out == calibrate.calibrate(view_with_merges(), embed, seed=7)


def test_no_threshold_when_decoys_are_as_near_as_the_true_pairs():
    out = calibrate.calibrate(view_with_merges(), lambda texts: [np.ones(3) for _ in texts], seed=7)
    assert out["threshold"] is None
    assert "no threshold" in calibrate.lines(out)[-1]


def test_no_merge_is_no_true_pair():
    view = view_with_merges()
    view.edges.clear()
    with pytest.raises(calibrate.CalibrateError):
        calibrate.calibrate(view, embed, seed=1)


def test_pairs_file_is_the_source_it_says():
    out = calibrate.calibrate(view_with_merges(), embed, seed=1, pairs=[("Concept", NAMES[0], NAMES[0] + " alias")])
    assert out["source"] == "pairs file" and out["pairs"]["true"] == 1


def test_command_has_help(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["kg", "links", "calibrate", "--help"])
    assert exc.value.code == 0
    assert "--seed" in capsys.readouterr().out
