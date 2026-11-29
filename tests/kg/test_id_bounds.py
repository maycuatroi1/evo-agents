"""Bounds on the ids a build makes (``evo_agents.kg.id_bounds``): a heading slug is cut to ``MAX_SLUG`` characters, a
record's long fragment anchors are shortened with a warning, and a node fact whose id no key of the hub's tables holds
is left out with an issue, instead of failing the whole build in Postgres."""

from __future__ import annotations

from types import SimpleNamespace

from evo_agents.kg.assembly import Facts
from evo_agents.kg.corpus import ItemRecord
from evo_agents.kg.id_bounds import MAX_ID_BYTES, MAX_ITEM_ID_BYTES, bound_records
from evo_agents.kg.text import MAX_SLUG, bounded, slugify, split_markdown


def test_a_short_slug_is_kept_and_a_long_one_keeps_its_start_and_a_hash():
    assert slugify("Tóm tắt nhanh") == "tóm-tắt-nhanh"
    page = "Khi MongoDB rò rỉ bí mật " * 800
    slug = slugify(page)
    assert len(slug) <= MAX_SLUG and slug.startswith("khi-mongodb-rò-rỉ-bí-mật")
    assert slug == slugify(page), "the same heading gives the same anchor"
    assert slugify(page + "x") != slug, "two long headings sharing a start stay apart"
    assert bounded(slug) == slug


def test_a_page_in_one_heading_gives_a_bounded_anchor_its_children_point_to():
    title = "word " * 5000
    sections = split_markdown(f"# {title}\n\nBody.\n\n## Child\n\nMore.\n")
    (top,) = [s for s in sections if s["level"] == 1]
    (child,) = [s for s in sections if s["level"] == 2]
    assert len(top["anchor"]) == MAX_SLUG and child["parent"] == top["anchor"]


def record(item_id: str, anchors: list[tuple[str, str | None]]) -> ItemRecord:
    fragments = [{"anchor": a, "text": a, "hash": "h", **({"parent": p} if p else {})} for a, p in anchors]
    return ItemRecord(item_id, "docs", False, "run", {"hash": "sha256:" + "1" * 64, "fragments": fragments})


def test_bound_records_shortens_long_anchors_and_their_children_parents():
    long = "x" * 17000
    kept = record("docs:doc:fine", [("intro", None)])
    cut = record("docs:doc:draft", [(long, None), ("child", long)])
    out, warnings = bound_records([kept, cut])
    assert out[0] is kept
    anchors = [f["anchor"] for f in out[1].record["fragments"]]
    assert anchors == [bounded(long), "child"]
    assert out[1].record["fragments"][1]["parent"] == bounded(long)
    assert out[1].record["hash"] != cut.record["hash"], "a memo entry made of the long anchor is not read back"
    assert cut.record["fragments"][0]["anchor"] == long, "the corpus keeps what the connector sent"
    assert len(warnings) == 1 and "docs:doc:draft" in warnings[0] and "17000 characters" in warnings[0]


def test_bound_records_leaves_out_an_item_whose_id_is_too_long():
    item_id = "docs:doc:" + "y" * MAX_ITEM_ID_BYTES
    out, warnings = bound_records([record(item_id, [("intro", None)])])
    assert out == [] and "left out" in warnings[0]


def test_facts_leave_out_an_oversized_node_and_the_edges_naming_it():
    facts = Facts(kinds=None)
    rec = SimpleNamespace(item_id="ent:item", source="ent")
    huge = "entity:" + "z" * MAX_ID_BYTES
    node = {"kind": "Concept", "props": {}, "status": "extracted", "conf": 0.5, "units": ["ent:item#"], "needs": []}
    facts.add_item(
        rec,
        [
            {"t": "node", "id": huge, "name": "z", **node},
            {"t": "node", "id": "entity:ok", "name": "ok", **node},
            {"t": "edge", "src": "entity:ok", "rel": "relates_to", "dst": huge, **node},
        ],
    )
    assert list(facts.nodes) == ["entity:ok"] and facts.edges == {}
    assert len(facts.issues) == 1 and "left out" in facts.issues[0] and facts.stats["ent"]["issues"] == 1
