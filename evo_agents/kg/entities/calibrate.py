"""The ``synonym_of`` threshold, chosen against decoys (``evo-agents kg links calibrate``, docs/kg.md)."""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Sequence

LOW = 0.70
HIGH = 0.95
STEP = 0.025
RATIO = 3.0
DECOYS = 4
MERGE_REL = "merged_from"
ENTITY_PREFIX = "entity:"

Pair = tuple[str, str, str]


class CalibrateError(Exception):
    pass


def thresholds() -> list[float]:
    count = round((HIGH - LOW) / STEP)
    return [round(LOW + i * STEP, 3) for i in range(count + 1)]


def entity_names(view) -> dict[str, list[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for n in view.snap.nodes:
        if n["id"].startswith(ENTITY_PREFIX) and n["props"].get("deprecated") is None:
            out[n["kind"]].add(n["name"])
    return {k: sorted(v) for k, v in sorted(out.items())}


def merged_pairs(view) -> list[Pair]:
    found: set[Pair] = set()
    for e in view.snap.edges:
        props = e["props"]
        if e["rel"] != MERGE_REL or props.get("undone") or e.get("deprecated"):
            continue
        a, b, kind = props.get("name"), props.get("with"), props.get("kind")
        if isinstance(a, str) and isinstance(b, str) and isinstance(kind, str) and a != b:
            found.add((kind, *sorted((a, b))))
    return sorted(found)


def decoys(true: Sequence[Pair], names: dict[str, list[str]], seed: int, per_pair: int = DECOYS):
    rng = random.Random(seed)
    held = {(k, a, b) for k, a, b in true}
    by_kind: dict[str, list[Pair]] = defaultdict(list)
    for p in true:
        by_kind[p[0]].append(p)
    shuffled: list[Pair] = []
    drawn: list[Pair] = []
    for kind in sorted(by_kind):
        pairs = by_kind[kind]
        pool = names.get(kind, [])
        for _ in range(per_pair):
            for i, (_, a, _b) in enumerate(pairs):
                if len(pairs) > 1:
                    j = rng.choice([x for x in range(len(pairs)) if x != i])
                    other = pairs[j][1 + rng.randrange(2)]
                    if other != a and (kind, *sorted((a, other))) not in held:
                        shuffled.append((kind, *sorted((a, other))))
                if len(pool) > 1:
                    x, y = rng.sample(pool, 2)
                    if (kind, *sorted((x, y))) not in held:
                        drawn.append((kind, *sorted((x, y))))
    return shuffled, drawn


def cosines(pairs: Sequence[Pair], embed: Callable[[list[str]], list]) -> list[float]:
    if not pairs:
        return []
    import numpy as np

    texts = sorted({t for _, a, b in pairs for t in (a, b)})
    vectors = np.asarray(embed(texts), dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.where(norms == 0, 1.0, norms)
    at = {t: i for i, t in enumerate(texts)}
    return [round(float(vectors[at[a]] @ vectors[at[b]]), 4) for _, a, b in pairs]


def share(values: Sequence[float], at: float) -> float:
    return round(sum(v >= at for v in values) / len(values), 4) if values else 0.0


def table(true: Sequence[float], shuffled: Sequence[float], random_: Sequence[float]) -> list[dict]:
    rows = []
    for t in thresholds():
        rows.append(
            {
                "threshold": t,
                "true": share(true, t),
                "shuffled": share(shuffled, t),
                "random": share(random_, t),
            }
        )
    return rows


def propose(rows: Sequence[dict], ratio: float = RATIO) -> float | None:
    for row in rows:
        decoy = max(row["shuffled"], row["random"])
        if row["true"] > 0 and row["true"] >= ratio * decoy:
            return row["threshold"]
    return None


def calibrate(view, embed: Callable[[list[str]], list], *, seed: int, pairs: Sequence[Pair] | None = None) -> dict:
    names = entity_names(view)
    source = "pairs file" if pairs is not None else f"{MERGE_REL} edges: merges the model decided and no writer undid"
    true = sorted(pairs) if pairs is not None else merged_pairs(view)
    if not true:
        raise CalibrateError(f"no true pair: the graph holds no {MERGE_REL} edge (merge on in the entities mapping)")
    shuffled, drawn = decoys(true, names, seed)
    t_cos, s_cos, r_cos = (cosines(p, embed) for p in (true, shuffled, drawn))
    rows = table(t_cos, s_cos, r_cos)
    return {
        "source": source,
        "seed": seed,
        "pairs": {"true": len(true), "shuffled": len(shuffled), "random": len(drawn)},
        "ratio": RATIO,
        "rows": rows,
        "threshold": propose(rows),
    }


def lines(out: dict) -> list[str]:
    n = out["pairs"]
    text = [
        f"true pairs from: {out['source']}",
        f"{n['true']} true, {n['shuffled']} shuffled, {n['random']} random pairs (seed {out['seed']})",
        "threshold  true  shuffled  random",
    ]
    text += [
        f"{r['threshold']:<9.3f}  {r['true']:.2f}  {r['shuffled']:.2f}      {r['random']:.2f}" for r in out["rows"]
    ]
    found = out["threshold"]
    text.append(
        f"proposed entities.synonym_threshold: {found}"
        if found is not None
        else f"no threshold has a true share {out['ratio']:g} times the decoys'"
    )
    return text
