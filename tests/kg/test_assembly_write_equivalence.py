from __future__ import annotations

import copy
import gc
import random
from types import SimpleNamespace

import pytest

from evo_agents.kg import assembly
from evo_agents.kg.assembly import Facts, _drop_dangling, _merge_edges, _merge_nodes, assemble
from evo_agents.kg.graph.model import Graph, edge_id
from evo_agents.schema.policy import TOP_AUDIENCE, Label, PolicyDNF, join_all


def _reference_dedupe(ds):
    seen = {}
    for d in ds:
        key = (tuple(sorted(d["units"])), tuple(sorted(d["needs"])))
        seen.setdefault(key, {"units": list(key[0]), "needs": list(key[1])})
    return [seen[k] for k in sorted(seen)]


def _reference_deriv_policy(d, unit_labels, node_policy):
    units = join_all(unit_labels[u] for u in d["units"] if u in unit_labels)
    needs = [node_policy[n] for n in d["needs"] if n in node_policy]
    assert units is not None or needs
    found = PolicyDNF.of(units) if units is not None else needs.pop(0)
    for policy in needs:
        found = found.conjoin(policy)
    return found


def _reference_element_policy(ds, unit_labels, node_policy):
    found = PolicyDNF.never()
    for d in ds:
        found = found.disjoin(_reference_deriv_policy(d, unit_labels, node_policy))
    assert found.atoms
    return found


def _reference_labelled(x, policy, branches):
    guards = [(atom, next((p for d, p in branches if d.admits(atom)), {})) for atom in policy]
    out = {**x, "props": guards[0][1], "label": guards[0][0]}
    out.pop("guards", None)
    return {**out, "guards": guards} if len(guards) > 1 else out


def _reference_write(graph, facts, merged, unit_labels):
    derivs = facts.derivs
    node_policy = {}
    for nid in merged.nodes:
        node_policy[nid] = _reference_element_policy(_reference_dedupe(derivs[nid]), unit_labels, node_policy)
    for item_id, found in facts.item_mentions.items():
        graph.mentions.setdefault(merged.remap(item_id), found)
    for nid, n in merged.nodes.items():
        branches = [(_reference_deriv_policy(d, unit_labels, node_policy), p) for d, p in facts.props_of[nid]]
        labelled = _reference_labelled(n, node_policy[nid], branches)
        graph.nodes[nid] = {**labelled, "aliases": sorted(merged.aliases.get(nid, []))}
        graph.derivations[nid] = _reference_dedupe(derivs[nid])
        graph.where[nid] = sorted(facts.where[nid])
    for (src, rel, dst), e in merged.edges.items():
        eid = edge_id(src, rel, dst)
        ds = _reference_dedupe(merged.edge_derivs[(src, rel, dst)])
        branches = [
            (_reference_deriv_policy(d, unit_labels, node_policy), p)
            for d, p in merged.edge_props[(src, rel, dst)]
            if all(n in node_policy for n in d["needs"])
        ]
        labelled = _reference_labelled(e, _reference_element_policy(ds, unit_labels, node_policy), branches)
        graph.edges[eid] = {"src": src, "rel": rel, "dst": dst, **labelled}
        graph.derivations[eid] = ds
        graph.where[eid] = sorted(merged.edge_where[(src, rel, dst)])


def _reference_assemble(graph, facts, unit_labels):
    merged = _merge_nodes(facts, graph.deprecations)
    _merge_edges(facts, merged)
    dangling = _drop_dangling(merged)
    _reference_write(graph, facts, merged, unit_labels)
    facts.errors.extend(assembly._key_errors(graph))
    return dangling


def _random_world(seed: int):
    rnd = random.Random(seed)
    audiences = [
        frozenset(),
        frozenset({"chat:5"}),
        frozenset({"chat:6"}),
        frozenset({"chat:5", "chat:6"}),
        TOP_AUDIENCE,
    ]
    units = {
        f"u{i}": Label(
            rnd.randint(0, 3), rnd.randint(0, 1), rnd.choice("TU"), frozenset({"northwind"}), rnd.choice(audiences)
        )
        for i in range(40)
    }
    unit_ids = [*units, "u-unlabelled"]
    node_ids = [f"code:{rnd.choice('abc')}{i}" for i in range(120)]
    facts = []
    for nid in node_ids:
        for _ in range(rnd.choice((1, 1, 2, 3, 6))):
            labelled = rnd.sample(list(units), rnd.randint(1, 2))
            facts.append(
                {
                    "t": "node",
                    "id": nid,
                    "kind": "Symbol",
                    "name": nid,
                    "props": rnd.choice(({}, {"n": 1}, {"n": 2, "doc": "x"}, {"doc": "y"})),
                    "status": rnd.choice(("parsed", "resolved", "extracted")),
                    "conf": rnd.choice((1.0, 0.5, None)),
                    "units": labelled + (["u-unlabelled"] if rnd.random() < 0.1 else []),
                    "needs": rnd.sample(node_ids, rnd.choice((0, 0, 1, 2))),
                    "where": [[f"f{rnd.randint(0, 9)}.py", rnd.randint(1, 50)] for _ in range(rnd.randint(0, 2))],
                }
            )
    for _ in range(500):
        src, dst = rnd.choice(node_ids), rnd.choice(node_ids)
        for _ in range(rnd.choice((1, 1, 2, 4))):
            needs = rnd.sample(node_ids, rnd.choice((0, 0, 1))) + (["code:gone"] if rnd.random() < 0.1 else [])
            facts.append(
                {
                    "t": "edge",
                    "src": src,
                    "rel": rnd.choice(("calls", "mentions", "imports")),
                    "dst": dst,
                    "props": rnd.choice(({}, {"w": 1}, {"w": 2})),
                    "status": rnd.choice(("parsed", "resolved")),
                    "conf": rnd.choice((1.0, 0.7)),
                    "units": [rnd.choice(unit_ids)],
                    "needs": needs,
                    "where": [[f"f{rnd.randint(0, 9)}.py", rnd.randint(1, 50)] for _ in range(rnd.randint(0, 2))],
                }
            )
    facts += [{"t": "same", "a": rnd.choice(node_ids), "b": rnd.choice(node_ids)} for _ in range(15)]
    rnd.shuffle(facts)
    mentions = [
        (SimpleNamespace(source="code", item_id=rnd.choice(node_ids)), {"t": "stats", "dangling": 1, "ambiguous": 2})
        for _ in range(20)
    ]
    found = Facts(kinds=None)
    rec = SimpleNamespace(source="code", item_id="item")
    for f in facts:
        found.add(rec, f)
    for r, f in mentions:
        found.add(r, f)
    return units, found


def _ordered(graph: Graph) -> dict:
    return {
        name: [(k, _deep(v)) for k, v in getattr(graph, name).items()]
        for name in ("nodes", "edges", "derivations", "where", "mentions")
    }


def _deep(x):
    if isinstance(x, dict):
        return [(k, _deep(v)) for k, v in x.items()]
    if isinstance(x, (list, tuple)):
        return [type(x).__name__, *(_deep(v) for v in x)]
    return x


@pytest.mark.parametrize("seed", range(12))
def test_the_write_gives_the_graph_of_the_reference_write_field_by_field_and_in_order(seed):
    units, facts = _random_world(seed)
    reference_facts = copy.deepcopy(facts)
    graph, reference = Graph(), Graph()
    dangling = assemble(graph, facts, units)
    reference_dangling = _reference_assemble(reference, reference_facts, units)
    assert dangling == reference_dangling
    assert facts.errors == reference_facts.errors
    assert _ordered(graph) == _ordered(reference)
    assert any("guards" in n for n in graph.nodes.values())
    assert any(n["aliases"] for n in graph.nodes.values())


def test_the_write_leaves_the_collector_as_it_found_it():
    units, facts = _random_world(0)
    assert gc.isenabled()
    assemble(Graph(), facts, units)
    assert gc.isenabled()
    gc.disable()
    try:
        assemble(Graph(), _random_world(1)[1], units)
        assert not gc.isenabled()
    finally:
        gc.enable()
