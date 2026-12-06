"""Bounds on the ids a build makes, so one oversized id costs its element, not the build."""

from __future__ import annotations

import dataclasses

from evo_agents.kg.protocol import sha256
from evo_agents.kg.text import MAX_SLUG, bounded

MAX_ID_BYTES = 2048  # UTF-8 bytes of a node id or an edge endpoint: a key the hub's btree indexes hold whole
MAX_ITEM_ID_BYTES = 1024
SAMPLE = 120


def oversized(node_id: str, limit: int = MAX_ID_BYTES) -> int:
    size = len(node_id.encode("utf-8"))
    return size if size > limit else 0


def sample(value: str) -> str:
    return value if len(value) <= SAMPLE else value[:SAMPLE] + "..."


def bound_records(records: list) -> tuple[list, list[str]]:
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
