import json
import sys
from dataclasses import replace

import pytest
import yaml

from evo_agents.cli import main
from evo_agents.kg import settings as kg_settings
from evo_agents.kg import strategy
from evo_agents.kg.bench import run as bench_run
from evo_agents.kg.buildfile.provenance import Provenance
from evo_agents.kg.project import load_project_at
from evo_agents.kg.rank import ppr
from evo_agents.kg.snapshot.core import Snapshot
from evo_agents.kg.visibility import Visibility
from tests.kg import built
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, make_project, write

ALPHA = "app:file:docs/alpha/launch.md"
BETA = "app:file:docs/beta/tail.md"
ZEPHYR = "entity:Concept:zephyr"
QUASAR = "entity:Concept:quasar"

MODEL = """import json, sys
req = json.load(sys.stdin)
nodes, edges = [], []
if "Zephyr" in req["text"]:
    nodes += [{"kind": "Concept", "name": "Zephyr", "conf": 0.9}, {"kind": "Concept", "name": "Quasar", "conf": 0.9}]
    edges.append({"src": "Zephyr", "rel": "depends_on", "dst": "Quasar"})
elif "glowing" in req["text"]:
    nodes.append({"kind": "Concept", "name": "Quasar", "conf": 0.9})
print(json.dumps({"nodes": nodes, "edges": edges, "usage": {"input_tokens": 1, "output_tokens": 1, "cost": 0}}))
"""


def entity_project(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "docs/alpha/launch.md", "# Launch\n\nThe Zephyr launcher starts the engine at dawn.\n")
    commit(app, "launch notes")
    write(app / "docs/beta/tail.md", "# Tail\n\nA glowing tail follows the comet across the sky.\n")
    commit(app, "tail notes")
    script = tmp_path / "model.py"
    script.write_text(MODEL)
    mapping = {
        "model": "fake-1",
        "command": [sys.executable, str(script)],
        "node_kinds": ["Concept"],
        "relations": ["depends_on"],
        "items": ["markdown"],
    }
    data = {
        "version": 1,
        "name": "ents",
        "knowledge": {"ontology": {"node_kinds": ["Concept"]}},
        "settings": {"entities": mapping},
        "steps": ["entities"],
    }
    chosen = project.harness.root / "strategies" / "ents.yaml"
    write(chosen, yaml.safe_dump(data))
    strategy.apply(strategy.load_file(chosen), project)
    project = load_project_at(project.harness.root, kg_env)
    built.sync_build(project)
    return project


def walk_on(project, **keys):
    tuning = kg_settings.read(project.root)
    kg_settings.write(project.root, kg_settings.of({"walk": keys or True}, tuning))


def ask(project, tool: str, args: dict, sink: str = "agent") -> dict:
    return hub_session(project, sink).call(tool, args)


def search_ids(project, query, sink="agent"):
    found = ask(project, "kg_search", {"query": query}, sink)
    assert not found.get("isError"), found
    return list(dict.fromkeys(r["id"].split("#", 1)[0] for r in found["structuredContent"]["results"]))


NODE_LABEL, EDGE_LABEL = (6, 10), (7, 10)


def hide(project, *, nodes=(), edges=(), top=(2, 0), audience=None):
    held = built.HELD[project.root]
    rows = held.rows

    def raised(row, at):
        row = list(row)
        if audience is None:
            row[at[0]] = 2
        else:
            row[at[1]] = json.dumps(audience)
        return tuple(row)

    held.rows = replace(
        rows,
        nodes=tuple(raised(r, NODE_LABEL) if r[0] in nodes else r for r in rows.nodes),
        edges=tuple(raised(r, EDGE_LABEL) if tuple(r[1:4]) in edges else r for r in rows.edges),
        top=(tuple(top), frozenset(audience) if audience else rows.top[1]),
    )


def test_walk_is_off_by_default_and_a_query_key_every_surface_takes():
    assert kg_settings.DEFAULT.walk is None and ppr.of(kg_settings.DEFAULT.walk) is None
    on = kg_settings.of({"walk": True})
    assert on.walk == kg_settings.of({"walk": "on"}).walk == kg_settings.of({"walk": {}}).walk
    assert ppr.of(on.walk) == ppr.Walk() and ppr.Walk().damping == 0.5 and ppr.Walk().passage_seed == 0.05
    assert list(on.walk) == sorted(on.walk)
    assert kg_settings.of({"walk": None}).walk is None and kg_settings.of({"walk": "off"}).walk is None
    assert kg_settings.rebuild_keys(kg_settings.DEFAULT, on) == []
    assert "walk" not in kg_settings.BUILD_KEYS
    held = kg_settings.of(json.loads(json.dumps(on.overrides())))
    assert held == on
    tuned = kg_settings.of({"walk": {"damping": 0.7, "hops": 3}})
    assert ppr.of(tuned.walk).damping == 0.7 and ppr.of(tuned.walk).hops == 3 and tuned.walk != on.walk


@pytest.mark.parametrize(
    "value", [{"nope": 1}, {"damping": 2}, {"hops": 1.5}, {"context": "yes"}, {"damping": "high"}, 3, "maybe"]
)
def test_a_walk_value_out_of_range_is_refused_with_the_key_named(value):
    with pytest.raises(kg_settings.SettingsError, match="walk"):
        kg_settings.of({"walk": value})


def test_kg_settings_sets_the_walk_and_undoes_it(tmp_path, kg_env, capsys, monkeypatch):
    from tests.kg.hub_graph import sign_in

    project = make_project(tmp_path, kg_env)
    sign_in(monkeypatch, project)
    argv = ["kg", "settings", "--project", str(project.harness.root), "--json"]
    assert main([*argv, "--set", 'walk={"damping": 0.6}', "--reason", "trial"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["settings"]["walk"]["damping"] == 0.6 and out["needs_rebuild"] == []
    assert main([*argv, "--set", "walk=on"]) == 0
    assert json.loads(capsys.readouterr().out)["settings"]["walk"]["damping"] == 0.5
    assert main([*argv, "--set", 'walk={"hops": 9}']) == 2
    assert "walk.hops" in capsys.readouterr().err
    assert main([*argv, "--set", "walk=null"]) == 0
    assert json.loads(capsys.readouterr().out)["settings"]["walk"] is None


def test_bench_settings_take_the_walk_and_two_walks_never_share_a_shard(tmp_path, monkeypatch):
    from evo_agents.kg.bench import selection

    one, two = tmp_path / "one.json", tmp_path / "two.json"
    one.write_text(json.dumps({"settings": {"walk": {"damping": 0.5}}}))
    two.write_text(json.dumps({"walk": {"damping": 0.6}}))
    first, second = selection.tuning_file(str(one)), selection.tuning_file(str(two))
    assert first["walk"]["damping"] == 0.5 and second["walk"]["damping"] == 0.6
    asked = []

    def ask(cache, bench, tasks, options):
        asked.append(options.tuning)
        return bench_run.Asked({}, {})

    monkeypatch.setattr(bench_run, "ask_repo", ask)
    for tuning in (first, second, first, None):
        bench_run.ask_repo_kept(tmp_path / "cache", "b", [], bench_run.Options(tuning=tuning))
    assert asked == [first, second, None]


def test_the_ranking_digest_reads_the_walk_module(tmp_path, monkeypatch):
    before = bench_run.ranking_digest()
    changed = tmp_path / "ppr.py"
    changed.write_text("# another walk\n")
    monkeypatch.setattr(ppr, "__file__", str(changed))
    assert bench_run.ranking_digest() != before


def test_the_walk_restarts_at_its_seeds_by_the_damping_and_spreads_both_ways():
    adj = {"a": {"b": 1.0}, "b": {"a": 1.0, "c": 1.0}, "c": {"b": 1.0}}
    found = ppr.personalized(adj, {"a": 1.0}, ppr.Walk(damping=0.5, steps=60))
    assert found["a"] > found["b"] > found["c"] > 0
    assert sum(found.values()) == pytest.approx(1.0)
    restless = ppr.personalized(adj, {"a": 1.0}, ppr.Walk(damping=0.9, steps=200))
    assert restless["c"] > found["c"]


def test_an_edge_weighs_its_relation_status_and_confidence():
    walk = ppr.Walk()
    assert ppr.weight({"rel": "mentions", "status": "parsed", "conf": None}, walk) == 1.0
    assert ppr.weight({"rel": "calls", "status": "resolved", "conf": 0.8}, walk) == pytest.approx(0.6 * 0.8)
    assert ppr.weight({"rel": "calls", "status": "resolved", "conf": 0.3}, walk) == 0.0
    assert ppr.weight({"rel": "mentions", "status": "proposed", "conf": 1.0}, walk) == 0.0
    assert ppr.weight({"rel": "in_source", "status": "parsed", "conf": None}, walk) == 0.0
    assert ppr.weight({"rel": "orbits", "status": "extracted", "conf": 0.9}, walk) == pytest.approx(0.9)


class FakeReader:
    def __init__(self, mentions):
        self.mentions = mentions

    def visible(self, ids):
        return set(ids)


def test_an_entity_seed_is_divided_by_its_documents_and_a_passage_seeds_at_passage_seed(monkeypatch):
    monkeypatch.setattr(ppr, "_documents_of", lambda reader, entity: reader.mentions[entity])
    reader = FakeReader({"entity:C:one": 1, "entity:C:many": 4})
    base = {"entity:C:one": 1.0, "entity:C:many": 1.0, "doc:a": 0.5}
    seeds = ppr.seed(reader, base, ppr.Walk())
    assert seeds == {"entity:C:one": 1.0, "entity:C:many": 0.25, "doc:a": pytest.approx(0.05 * 0.5)}


def test_without_an_entity_among_the_matches_the_walk_seeds_at_the_matches(monkeypatch):
    monkeypatch.setattr(ppr, "subgraph", lambda reader, seeds, walk: {})
    seeds = ppr.seed(FakeReader({}), {"doc:a": 1.0, "doc:b": 0.5}, ppr.Walk())
    assert seeds == {"doc:a": pytest.approx(1.0), "doc:b": pytest.approx(0.125)}


def test_the_walk_finds_a_note_through_the_entity_two_notes_share(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    plain = search_ids(project, "zephyr launcher")
    assert ALPHA in plain and BETA not in plain
    walk_on(project)
    walked = search_ids(project, "zephyr launcher")
    assert ALPHA in walked and BETA in walked
    assert walked.index(ALPHA) < walked.index(BETA)


def test_a_project_without_walk_ranks_as_before(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    queries = ("zephyr launcher", "search", "glowing tail")

    def answers():
        session = hub_session(project, "agent")
        return [session.call("kg_search", {"query": q}) for q in queries], session.call(
            "kg_context", {"query": "zephyr"}
        )

    before = answers()
    walk_on(project)
    assert answers() != before
    kg_settings.write(project.root, kg_settings.of({"walk": None}, kg_settings.read(project.root)))
    assert answers() == before


def test_kg_context_fills_its_budget_by_the_walk_in_the_same_format(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    plain = ask(project, "kg_context", {"query": "zephyr launcher"})["structuredContent"]
    walk_on(project)
    walked = ask(project, "kg_context", {"query": "zephyr launcher"})["structuredContent"]
    assert set(walked) == set(plain)
    assert {"build", "seeds", "nodes", "edges", "left_out", "summary"} <= set(walked)
    nodes = {n["id"] for n in walked["nodes"]}
    assert {BETA, QUASAR} <= {n.split("#", 1)[0] for n in nodes}
    shown = {e["src"] for e in walked["edges"]} | {e["dst"] for e in walked["edges"]}
    assert shown <= nodes


def test_the_walk_never_passes_a_hidden_node(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    walk_on(project)
    hide(project, nodes={QUASAR})
    assert BETA in search_ids(project, "zephyr launcher", "wide")
    for found in (
        ask(project, "kg_search", {"query": "zephyr launcher"}),
        ask(project, "kg_context", {"query": "zephyr launcher"}),
    ):
        text = json.dumps(found)
        assert "tail.md" not in text and "quasar" not in text.lower()


def test_the_walk_never_passes_a_hidden_edge(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    walk_on(project)
    hide(project, edges={(BETA, "mentions", QUASAR)})
    assert BETA in search_ids(project, "zephyr launcher", "wide")
    assert BETA not in search_ids(project, "zephyr launcher", "agent")
    context = ask(project, "kg_context", {"query": "zephyr launcher"})
    assert "tail.md" not in json.dumps(context)


def test_the_walk_never_passes_a_node_hidden_by_its_audience(tmp_path, kg_env):
    project = entity_project(tmp_path, kg_env)
    walk_on(project)
    hide(project, nodes={QUASAR}, top=(1, 0), audience=["group:lumen-core"])
    assert BETA not in search_ids(project, "zephyr launcher", "agent")
    assert "tail.md" not in json.dumps(ask(project, "kg_context", {"query": "zephyr launcher"}))


def test_a_graph_without_entities_walks_from_its_text_matches(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    built.sync_build(project)
    plain = search_ids(project, "rank_results")
    walk_on(project)
    walked = search_ids(project, "rank_results")
    assert walked and walked[0] == plain[0] == "symbol:app:app/search.py::rank_results"
    context = ask(project, "kg_context", {"query": "rank_results"})
    assert not context.get("isError") and context["structuredContent"]["nodes"]


HUB_ADJ = {
    "doc:a": {"doc:h": 1.0, "doc:x": 1.0},
    "doc:b": {"doc:h": 1.0},
    "doc:c": {"doc:h": 1.0},
    "doc:h": {"doc:a": 1.0, "doc:b": 1.0, "doc:c": 1.0, **{f"doc:o{n}": 1.0 for n in range(4)}},
    "doc:x": {"doc:a": 1.0},
    **{f"doc:o{n}": {"doc:h": 1.0} for n in range(4)},
}
HUB_SCORED = [("doc:a", 3.0), ("doc:b", 2.0), ("doc:c", 1.0)]


def hub_order(monkeypatch, walk, seeds=(1.0, 1.0, 1.0)):
    seeds = dict(zip(("doc:a", "doc:b", "doc:c"), seeds, strict=True))
    found = ppr.personalized(HUB_ADJ, seeds, walk)
    monkeypatch.setattr(ppr, "walked", lambda store, base, walk, visibility: (found, HUB_ADJ))
    return found, ppr.order(None, HUB_SCORED, walk, Visibility.everything())


def test_a_hub_joined_to_every_seed_ranks_below_the_best_text_matches(monkeypatch):
    found, ids = hub_order(monkeypatch, ppr.Walk())
    assert found["doc:h"] > max(found[i] for i, _ in HUB_SCORED)
    assert ids[:3] == ["doc:a", "doc:b", "doc:c"]


def test_a_reached_node_ranks_by_its_walk_score_per_edge(monkeypatch):
    found, ids = hub_order(monkeypatch, ppr.Walk(top_matches=1), seeds=(1.0, 0.1, 0.1))
    assert found["doc:h"] > found["doc:x"]
    assert ids.index("doc:x") < ids.index("doc:h")


def test_a_walk_with_top_matches_0_orders_as_before(monkeypatch):
    found, ids = hub_order(monkeypatch, ppr.Walk(top_matches=0))
    assert ids == sorted(found, key=lambda i: (-found[i], i))
    assert ids[0] == "doc:h"


def test_top_matches_is_a_walk_key_of_0_to_20():
    assert kg_settings.of({"walk": True}).walk["top_matches"] == 3
    assert kg_settings.of({"walk": {"top_matches": 0}}).walk["top_matches"] == 0
    for bad in (21, -1, 1.5):
        with pytest.raises(kg_settings.SettingsError, match="walk.top_matches"):
            kg_settings.of({"walk": {"top_matches": bad}})


CHAT = '["chat:41"]'


def walk_rows(seed: int = 3, sources: tuple[str, ...] = ("lumen",)) -> tuple:
    import random

    rnd = random.Random(seed)

    def label(row_lvl=0, aud=None):
        return (row_lvl if rnd.random() < 0.08 else 0, 0, "U", aud if aud else (CHAT if rnd.random() < 0.05 else None))

    nodes, edges = [], []
    docs = [f"{sources[i % len(sources)]}:file:docs/n{i:03d}.md" for i in range(300)]
    entities = [f"entity:Concept:c{i:02d}" for i in range(30)]
    for nid in docs + entities:
        lvl, loc, integrity, aud = label(1)
        props = {"deprecated": {"reason": "old"}} if rnd.random() < 0.03 else {}
        if len(sources) > 1 and ppr.is_entity(nid) and int(nid[-2:]) % 2 == 0:
            props["repo"] = sources[0]
        kind = "Concept" if ppr.is_entity(nid) else "File"
        nodes.append(
            (nid, kind, nid.rsplit("/", 1)[-1], json.dumps(props), "parsed", 1.0, lvl, loc, integrity, "[]", aud, None)
        )
    rels = (("calls", "resolved"), ("imports", "parsed"), ("depends_on", "extracted"), ("touches", "proposed"))

    def add(src, rel, dst, status):
        lvl, loc, integrity, aud = label(1)
        props = {"deprecated": {"reason": "old"}} if rnd.random() < 0.02 else {}
        conf = rnd.choice((0.3, 0.5, 0.6, 0.75, 0.9, 1.0))
        edges.append(
            (f"e:{len(edges):06d}", src, rel, dst, json.dumps(props), status, conf, lvl, loc, integrity, aud, None)
        )

    for e in entities:
        for d in rnd.sample(docs, rnd.choice((1, 3, 8, 40))):
            add(d, "mentions", e, "extracted")
        for d in rnd.sample(docs, 2):
            add(e, "implemented_by", d, "resolved")
    hubs = docs[:3]
    for h in hubs:
        for d in rnd.sample(docs, 120):
            add(h, "imports", d, "parsed")
    for _ in range(1500):
        rel, status = rnd.choice(rels)
        a, b = rnd.choice(docs), rnd.choice(docs + entities)
        add(a, rel, b, status)
        if rnd.random() < 0.05:
            add(a, "calls", b, "resolved")
    add(docs[5], "calls", docs[5], "resolved")
    add(docs[6], "in_repo", docs[7], "parsed")
    return tuple(sorted(nodes)), tuple(edges)


def walk_questions(snap, count: int = 40, seed: int = 4) -> list[list]:
    import random

    rnd = random.Random(seed)
    ids = list(snap.ids)
    out = []
    for q in range(count):
        picked = rnd.sample(ids, rnd.choice((3, 10, 25)))
        if q % 3 == 0:
            picked = [i for i in picked if not ppr.is_entity(i)]
        scores = sorted((rnd.random() for _ in picked), reverse=True)
        scored = [[i, s] for i, s in zip(picked, scores, strict=True)]
        if q % 5 == 0:
            scored.insert(0, [rnd.choice(ids), None])
        if q % 7 == 0:
            scored.append(["lumen:file:docs/gone.md", 0.01])
        out.append([tuple(x) for x in scored])
    return out


def same_but_ties(got: list, want: list, scores: dict) -> bool:
    if sorted(got) != sorted(want):
        return False
    return all(
        a == b or abs(scores.get(a, 0.0) - scores.get(b, 0.0)) <= ppr.TOL for a, b in zip(got, want, strict=True)
    )


WALKS = (
    ppr.Walk(),
    ppr.Walk(entity_code=True, conf_floor=0.7),
    ppr.Walk(fanout=4, widen=6, max_nodes=40, hops=3, seeds=8, keep=10, top_matches=1),
    ppr.Walk(fanout=2, widen=3, top_matches=0, passage_seed=0.0),
)


def walk_readers(snap):
    out = [(snap.view(), Visibility.everything())]
    for clearance, audience, deprecated in (
        ((0, 0), frozenset(), False),
        ((1, 0), frozenset(), False),
        ((0, 0), frozenset({"chat:41"}), True),
        ((1, 0), frozenset({"chat:41"}), False),
    ):
        view = snap.view()
        asked = Visibility(clearance=clearance, audience=audience).asking(deprecated=deprecated)
        out.append((view, asked.reading(view)))
    return out


def test_the_array_walk_orders_as_the_loop_and_hides_what_it_hides(monkeypatch):
    np = pytest.importorskip("numpy")
    from evo_agents.kg.snapshot import walk as snapshot_walk
    from evo_agents.kg.snapshot.core import Snapshot, StoreRows

    nodes, edges = walk_rows()
    snap = Snapshot.from_stored(StoreRows("sha256:w", nodes, edges, (), {}, ((1, 0), frozenset({"chat:41"}))))
    assert snap.walk is not None
    questions = walk_questions(snap)
    readers = walk_readers(snap)
    assert [v.sees_all for _, v in readers] == [True, False, False, False, True]
    fast = {}
    for r, (view, visibility) in enumerate(readers):
        assert snapshot_walk.graph_for(view, visibility) is not None
        for w, walk in enumerate(WALKS):
            for q, scored in enumerate(questions):
                fast[r, w, q] = (
                    ppr.order(view, scored, walk, visibility),
                    ppr.run(view, dict(ppr._rels(scored)), walk, visibility),
                )
    monkeypatch.setattr(snapshot_walk, "_np", None)
    reached = 0
    for r, (view, visibility) in enumerate(readers):
        for w, walk in enumerate(WALKS):
            for q, scored in enumerate(questions):
                order, scores = fast[r, w, q]
                loop = ppr.run(view, dict(ppr._rels(scored)), walk, visibility)
                assert same_but_ties(order, ppr.order(view, scored, walk, visibility), loop), (r, w, q)
                assert scores.keys() == loop.keys(), (r, w, q)
                assert [scores[k] for k in loop] == pytest.approx([loop[k] for k in loop], abs=ppr.TOL)
                seen = view.nodes(scores)
                assert all(visibility.seen(n) for n in seen.values()) and len(seen) == len(scores)
                reached += len(set(scores) - {i for i, _ in scored})
    assert reached > 1000
    assert np is not None


SCOPES = (("lumen", "northwind"), ("lumen",), ("nowhere",), ())


def scoped_readers(view_of, snap):
    from evo_agents.kg.graph.scope import GraphScope

    out = []
    for sources in SCOPES:
        for clearance, audience, deprecated in (
            ((2, 0), frozenset({"chat:41"}), False),
            ((1, 0), frozenset({"chat:41"}), False),
            ((0, 0), frozenset(), False),
            ((0, 0), frozenset({"chat:41"}), True),
        ):
            view = view_of(snap)
            asked = Visibility(clearance=clearance, audience=audience).asking(
                deprecated=deprecated, scope=GraphScope("g", sources)
            )
            out.append((sources, view, asked.reading(view)))
    return out


def scoped_walk_snapshot():
    from evo_agents.kg.snapshot.core import Snapshot, StoreRows

    nodes, edges = walk_rows(sources=("lumen", "northwind", "lumen", "elsewhere"))
    return Snapshot.from_stored(StoreRows("sha256:w", nodes, edges, (), {}, ((2, 0), frozenset({"chat:41"}))))


def check_scoped_walks(snap, readers, monkeypatch, sees):
    from evo_agents.kg.snapshot import walk as snapshot_walk

    questions = walk_questions(snap, count=24)
    fast = {}
    for r, (_, view, visibility) in enumerate(readers):
        for w, walk in enumerate(WALKS):
            for q, scored in enumerate(questions):
                fast[r, w, q] = (
                    ppr.order(view, scored, walk, visibility),
                    ppr.run(view, dict(ppr._rels(scored)), walk, visibility),
                )
    monkeypatch.setattr(snapshot_walk, "_np", None)
    reached = 0
    for r, (sources, view, visibility) in enumerate(readers):
        reference = sees(r)
        for w, walk in enumerate(WALKS):
            for q, scored in enumerate(questions):
                order, scores = fast[r, w, q]
                loop = ppr.run(reference, dict(ppr._rels(scored)), walk, visibility)
                assert same_but_ties(order, ppr.order(reference, scored, walk, visibility), loop), (r, w, q)
                assert scores.keys() == loop.keys(), (r, w, q)
                assert [scores[k] for k in loop] == pytest.approx([loop[k] for k in loop], abs=ppr.TOL)
                assert all(visibility.seen(n) for n in view.nodes(scores).values())
                reached += len(set(scores) - {i for i, _ in scored})
        if not sources:
            assert not any(fast[r, w, q][1] for w in range(len(WALKS)) for q in range(len(questions)))
    assert reached > 200


def test_a_scoped_reader_walks_the_arrays_as_the_loop_does(monkeypatch):
    pytest.importorskip("numpy")
    from evo_agents.kg.snapshot import walk as snapshot_walk

    snap = scoped_walk_snapshot()
    assert snap.walk is not None
    readers = scoped_readers(lambda s: s.view(), snap)
    assert any(view.ceiling is None for _, view, _ in readers)
    for _, view, visibility in readers:
        assert snapshot_walk.graph_for(view, visibility) is not None
    check_scoped_walks(snap, readers, monkeypatch, lambda r: readers[r][1])


def test_a_scoped_reader_of_a_build_file_walks_as_the_loop_does(tmp_path, monkeypatch):
    pytest.importorskip("evo_kgcore")
    pytest.importorskip("numpy")
    from evo_agents.kg.buildfile.view import BuildFile
    from evo_agents.kg.buildfile.write import write
    from evo_agents.kg.snapshot.core import StoreRows

    snap = scoped_walk_snapshot()
    nodes, edges = walk_rows(sources=("lumen", "northwind", "lumen", "elsewhere"))
    rows = StoreRows("sha256:w", nodes, edges, (), {}, ((2, 0), frozenset({"chat:41"})))
    opened = BuildFile.open(write(rows, tmp_path))
    readers = scoped_readers(lambda s: opened.view(), snap)
    for _, view, visibility in readers:
        assert view._walk_sight(visibility) is not None
    check_scoped_walks(snap, readers, monkeypatch, lambda r: scoped_readers(lambda s: s.view(), snap)[r][1])


class CountingProvenance(Provenance):
    def __init__(self):
        self.calls = 0

    def of(self, elem_id):
        self.calls += 1
        return (), ()


class BatchedProvenance(CountingProvenance):
    def __init__(self):
        super().__init__()
        self.trips = 0

    def of(self, elem_id):
        self.trips += 1
        return super().of(elem_id)

    def of_many(self, elem_ids):
        self.trips += 1
        return {i: super(BatchedProvenance, self).of(i) for i in dict.fromkeys(elem_ids)}


def scoped_walk_calls(tmp_path, unrelated: int, provenance=CountingProvenance) -> tuple:
    from evo_agents.kg.buildfile.view import BuildFile
    from evo_agents.kg.buildfile.write import write
    from evo_agents.kg.graph.scope import GraphScope
    from evo_agents.kg.snapshot.core import StoreRows

    nodes, edges = walk_rows()
    extra = tuple(
        (f"unrelated:file:docs/u{i:05d}.md", "File", f"u{i}", "{}", "parsed", 1.0, 0, 0, "U", "[]", None, None)
        for i in range(unrelated)
    )
    ceiling = ((2, 0), frozenset({"chat:41"}))
    rows = StoreRows("sha256:w", tuple(sorted(nodes + extra)), edges, (), {}, ceiling)
    counting = provenance()
    opened = BuildFile.open(write(rows, tmp_path / str(unrelated)), provenance=counting)
    view = opened.view()
    scope = GraphScope("g", ("lumen",))
    visibility = Visibility(clearance=(2, 0), audience=frozenset({"chat:41"})).asking(scope=scope)
    reading = visibility.reading(view)
    walk = ppr.Walk()
    snap = Snapshot.from_stored(StoreRows("sha256:w", nodes, edges, (), {}, ceiling))
    scored = walk_questions(snap, count=1)[0]
    scores = ppr.run(view, dict(ppr._rels(scored)), walk, reading)
    return counting, ppr.order(view, scored, walk, reading), scores


def test_a_scoped_walk_over_remote_provenance_does_not_read_unrelated_nodes(tmp_path):
    pytest.importorskip("evo_kgcore")
    pytest.importorskip("numpy")
    base_counting, base_order, base_scores = scoped_walk_calls(tmp_path, 0)
    base_calls = base_counting.calls
    assert base_calls > 0
    for unrelated in (2000, 10000):
        counting, order, scores = scoped_walk_calls(tmp_path, unrelated)
        assert counting.calls == base_calls
        assert order == base_order
        assert list(scores) == list(base_scores)
        assert [scores[k] for k in scores] == pytest.approx([base_scores[k] for k in scores], abs=ppr.TOL)


def test_a_scoped_walk_reads_remote_provenance_in_batches_with_the_same_answer(tmp_path):
    pytest.importorskip("evo_kgcore")
    pytest.importorskip("numpy")
    single, single_order, single_scores = scoped_walk_calls(tmp_path / "single", 0)
    batched, order, scores = scoped_walk_calls(tmp_path / "batched", 0, BatchedProvenance)
    assert order == single_order
    assert list(scores) == list(single_scores)
    assert [scores[k] for k in scores] == pytest.approx([single_scores[k] for k in scores], abs=ppr.TOL)
    assert batched.calls == single.calls
    assert batched.trips < single.calls / 2 and batched.trips <= 8


def frontier_rows(seeds: int, per_seed: int):
    from evo_agents.kg.snapshot.core import StoreRows

    nodes, edges, wheres = [], [], []
    for s in range(seeds):
        nodes.append((f"lumen:file:s{s:03d}", "File", f"s{s}", "{}", "parsed", 1.0, 0, 0, "U", "[]", None, None))
        for t in range(per_seed):
            there = f"other:file:s{s:03d}t{t:04d}"
            nodes.append((there, "File", there, "{}", "parsed", 1.0, 0, 0, "U", "[]", None, None))
            edges.append(
                (
                    f"e:{len(edges):06d}",
                    f"lumen:file:s{s:03d}",
                    "imports",
                    there,
                    "{}",
                    "parsed",
                    1.0,
                    0,
                    0,
                    "U",
                    "[]",
                    None,
                    None,
                )[:12]
            )
            if t % 3 == 0:
                wheres.append((there, "lumen:u", None))
    ceiling = ((2, 0), frozenset({"chat:41"}))
    return StoreRows("sha256:f", tuple(sorted(nodes)), tuple(edges), (), {}, ceiling, wheres=tuple(wheres))


class BoundedProvenance(Provenance):
    def __init__(self, rows, batched: bool):
        from evo_agents.kg.buildfile.provenance import RowsProvenance

        self.held, self.batched = RowsProvenance.of_rows(rows), batched
        self.sizes, self.singles, self.view = [], 0, None
        self.most_held = 0

    def of(self, elem_id):
        self.singles += 1
        return self.held.of(elem_id)

    def of_many(self, elem_ids):
        if not self.batched:
            raise OSError("the prefetch fails")
        self.sizes.append(len(list(elem_ids)))
        return self.held.of_many(elem_ids)


def frontier_walk(tmp_path, rows, batched: bool, seeds: int, per_seed: int):
    from evo_agents.kg.buildfile.view import BuildFile
    from evo_agents.kg.buildfile.write import write

    provenance = BoundedProvenance(rows, batched)
    view = BuildFile.open(write(rows, tmp_path), provenance=provenance).view()
    held = view._provenance

    class Watched(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            provenance.most_held = max(provenance.most_held, len(self))

        def update(self, other):
            super().update(other)
            provenance.most_held = max(provenance.most_held, len(self))

    view._provenance = Watched(held)
    found, adj = walk_frontier(view, seeds, per_seed)
    return provenance, found, adj


def walk_frontier(view, seeds: int, per_seed: int):
    from evo_agents.kg.graph.scope import GraphScope

    scope = GraphScope("g", ("lumen",))
    visibility = Visibility(clearance=(2, 0), audience=frozenset({"chat:41"})).asking(scope=scope)
    walk = ppr.Walk(widen=seeds, fanout=per_seed, hops=1, max_nodes=20_000)
    return ppr.walked(view, {f"lumen:file:s{s:03d}": 1.0 for s in range(seeds)}, walk, visibility.reading(view))


def test_a_wide_scoped_frontier_reads_remote_provenance_in_bounded_batches_with_the_same_answer(tmp_path):
    pytest.importorskip("evo_kgcore")
    from evo_agents.kg.buildfile.view import PROVENANCE_HELD

    seeds, per_seed = 140, 500
    rows = frontier_rows(seeds, per_seed)
    batched, found, adj = frontier_walk(tmp_path / "batched", rows, True, seeds, per_seed)
    single, found_single, adj_single = frontier_walk(tmp_path / "single", rows, False, seeds, per_seed)
    assert found == found_single and adj == adj_single
    assert len(found) > seeds, "the targets the provenance places in the scope are reached"
    assert batched.sizes and max(batched.sizes) <= PROVENANCE_HELD
    assert batched.most_held <= PROVENANCE_HELD and single.most_held <= PROVENANCE_HELD
    assert batched.singles + len(batched.sizes) < single.singles / 2


def test_a_failing_prefetch_does_not_fail_a_walk_that_reads_its_provenance_singly(tmp_path):
    pytest.importorskip("evo_kgcore")
    rows = frontier_rows(3, 12)
    failing, found, _ = frontier_walk(tmp_path, rows, False, 3, 12)
    assert failing.singles > 0 and len(found) > 3


def test_a_scoped_walk_scores_nothing_outside_the_scope():
    pytest.importorskip("numpy")
    snap = scoped_walk_snapshot()
    (_, view, visibility) = next(r for r in scoped_readers(lambda s: s.view(), snap) if r[0] == ("lumen",))
    docs = [i for i in snap.ids if not ppr.is_entity(i)]
    scored = {i: 1.0 / (k + 1) for k, i in enumerate(docs[::7][:20])}
    scores = ppr.run(view, scored, ppr.Walk(), visibility)
    assert scores
    assert all(i.startswith("lumen:") for i in scores if not ppr.is_entity(i))
    assert not {i for i in scored if not i.startswith("lumen:")} & set(scores)


def test_a_reader_the_arrays_cannot_stand_for_walks_with_the_loop():
    pytest.importorskip("numpy")
    from evo_agents.kg.snapshot import walk as snapshot_walk
    from evo_agents.kg.snapshot.core import Snapshot, StoreRows

    nodes, edges = walk_rows()
    snap = Snapshot.from_stored(StoreRows("sha256:w", nodes, edges, (), {}, ((1, 0), frozenset({"chat:41"}))))
    view = snap.view()
    reader = Visibility(clearance=(0, 0)).asking().reading(view)
    view.ceiling = (1, 0)
    assert snapshot_walk.graph_for(view, reader) is None


def test_a_delta_carries_the_walk_a_full_read_builds():
    np = pytest.importorskip("numpy")
    from evo_agents.kg.snapshot.core import Snapshot, StoreRows
    from evo_agents.kg.snapshot.delta.core import Delta

    nodes, edges = walk_rows()
    top = ((1, 0), frozenset({"chat:41"}))
    base = StoreRows("sha256:w", nodes, edges, (), {}, top)
    by_node, by_edge = {n[0]: list(n) for n in nodes}, {e[0]: list(e) for e in edges}
    touched_nodes, touched_edges = set(), set()
    deprecated = [n for n in by_node.values() if "deprecated" in n[3]][:2]
    plain = [n for n in by_node.values() if n[3] == "{}"][:3]
    for row in deprecated:
        row[3] = "{}"
    for row in plain:
        row[3] = json.dumps({"deprecated": {"reason": "replaced"}})
    touched_nodes |= {n[0] for n in deprecated + plain}
    for row in [e for e in by_edge.values() if e[5] == "extracted"][:20]:
        row[6] = 0.95 if row[6] < 0.7 else 0.4
        touched_edges.add(row[0])
    gone = "entity:Concept:c03"
    del by_node[gone]
    touched_nodes.add(gone)
    for eid in [e[0] for e in by_edge.values() if gone in (e[1], e[3])]:
        del by_edge[eid]
        touched_edges.add(eid)
    new = "lumen:file:docs/new.md"
    by_node[new] = [new, "File", "new.md", "{}", "parsed", 1.0, 0, 0, "U", "[]", None, None]
    touched_nodes.add(new)
    for k, (src, rel, dst) in enumerate(
        (("entity:Concept:c04", "implemented_by", new), (new, "mentions", "entity:Concept:c04"), (new, "calls", new))
    ):
        by_edge[f"e:9{k:05d}"] = [f"e:9{k:05d}", src, rel, dst, "{}", "resolved", 0.9, 0, 0, "U", None, None]
        touched_edges.add(f"e:9{k:05d}")
    after = StoreRows(
        "sha256:w2",
        tuple(sorted(tuple(n) for n in by_node.values())),
        tuple(tuple(e) for e in by_edge.values()),
        (),
        {},
        top,
    )
    alive = {n[0] for n in after.nodes}
    delta = Delta(
        base=base.content_hash,
        content_hash=after.content_hash,
        top=top,
        summary={},
        node_ids=tuple(sorted(touched_nodes)),
        nodes=tuple(tuple(by_node[i]) for i in sorted(touched_nodes) if i in by_node),
        edge_ids=tuple(sorted(touched_edges)),
        edges=tuple(tuple(by_edge[i]) for i in sorted(touched_edges) if i in by_edge)
        + tuple(
            tuple(e)
            for e in by_edge.values()
            if (e[1] in touched_nodes or e[3] in touched_nodes) and e[1] in alive and e[0] not in touched_edges
        ),
    )
    got = Snapshot.from_stored(base).apply_changes(delta)
    want = Snapshot.from_stored(after)
    assert got.edges == want.edges and got.walk is not None and want.walk is not None
    for i, (mine, theirs) in enumerate(zip(got.walk.arrays(), want.walk.arrays(), strict=True)):
        assert mine.dtype == theirs.dtype and np.array_equal(mine, theirs), i


def test_a_provenance_asked_over_the_wire_sends_bounded_batches():
    from evo_agents.hub.kg.serve.answering import Asking
    from evo_agents.kg.buildfile.provenance import PROVENANCE_BATCH

    class Wire:
        def __init__(self):
            self.sizes = []

        def ask(self, ref, elem_ids):
            self.sizes.append(len(elem_ids))
            return {i: ((("u", None),), ()) for i in elem_ids}

    wire = Wire()
    wanted = [f"e:{i}" for i in range(PROVENANCE_BATCH * 3 + 5)]
    found = Asking(wire, 1).of_many([*wanted, wanted[0]])
    assert list(found) == wanted
    assert wire.sizes == [PROVENANCE_BATCH] * 3 + [5]
