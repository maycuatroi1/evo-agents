"""Bounds on the ids a build makes, so one oversized id costs its element, not the build.

The hub keeps a graph in Postgres tables keyed by node id, edge endpoint and row key (``kg_nodes``, ``kg_edges``,
``kg_provenance``), and a btree index refuses a key past about 2.7 KB: before these bounds one section whose heading
held a whole page (a 17 000-character anchor) failed every build of its project with ``index row requires ... bytes``.

Two bounds, both reported in the build's coverage instead of raised:

- ``bound_records``: a fragment anchor longer than ``text.MAX_SLUG`` characters is shortened the way ``text.slugify``
  now shortens a heading slug (its start and a hash of the whole), its children's ``parent`` with it, so the section,
  its unit and its edges keep one id; an item whose id is over ``MAX_ITEM_ID_BYTES`` is left out.
- ``oversized``: the check ``assembly.Facts`` makes of every node and edge fact, whatever made its id (an extracted
  entity, a symbol); a node over ``MAX_ID_BYTES`` is left out with an issue, and the edges naming it with it.
"""

from __future__ import annotations

import dataclasses

from evo_agents.kg.protocol import sha256
from evo_agents.kg.text import MAX_SLUG, bounded

MAX_ID_BYTES = 2048  # UTF-8 bytes of a node id or an edge endpoint: a key the hub's btree indexes hold whole
MAX_ITEM_ID_BYTES = 1024  # an item id leaves room for a fragment anchor of MAX_SLUG characters after it
SAMPLE = 120  # characters of an oversized id a message quotes


def oversized(node_id: str, limit: int = MAX_ID_BYTES) -> int:
    """The UTF-8 size of ``node_id`` when it is over ``limit`` bytes, else 0."""
    size = len(node_id.encode("utf-8"))
    return size if size > limit else 0


def sample(value: str) -> str:
    """The start of ``value``, for a message."""
    return value if len(value) <= SAMPLE else value[:SAMPLE] + "..."


def bound_records(records: list) -> tuple[list, list[str]]:
    """``records`` (``corpus.ItemRecord``) with every fragment anchor bounded, and the warnings of what changed.

    A record whose anchors change gets a new hash (its own and a mark), so a memo entry made of its long anchors is not
    read back; the corpus keeps the record as the connector sent it."""
    out, warnings = [], []
    for rec in records:
        size = oversized(rec.item_id, MAX_ITEM_ID_BYTES)
        if size:
            warnings.append(
                f"item {sample(rec.item_id)} left out: its id is {size} bytes, over the {MAX_ITEM_ID_BYTES} an item id"
                " may have"
            )
            continue
        frags = rec.record.get("fragments") or []
        renamed = {f["anchor"]: bounded(f["anchor"]) for f in frags if len(f["anchor"]) > MAX_SLUG}
        if not renamed:
            out.append(rec)
            continue
        fragments = [
            {
                **f,
                "anchor": renamed.get(f["anchor"], f["anchor"]),
                **({"parent": renamed.get(f["parent"], f["parent"])} if f.get("parent") else {}),
            }
            for f in frags
        ]
        record = {**rec.record, "fragments": fragments, "hash": sha256(f"{rec.record['hash']}\x1fbounded-anchors")}
        out.append(dataclasses.replace(rec, record=record))
        for long, short in renamed.items():
            warnings.append(
                f"item {rec.item_id}: fragment anchor of {len(long)} characters shortened to {short!r}"
                f" (over the {MAX_SLUG} an anchor may have)"
            )
    return out, warnings
