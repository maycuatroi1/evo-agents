"""The ``synonym_of`` threshold, chosen with decoys (``evo-agents kg links calibrate``, plan kg-sql-schema-coverage-lift a8).

``entity_links.synonyms`` links two entities of one kind whose names are at least ``synonym_threshold`` apart in
cosine. A threshold read off nothing can be too low (every pair of related names is a synonym) or too high. Here it is
read off pairs a person can trust:

- True pairs. The names two items stated as one entity, decided by the model in the entity merge and kept in the
  graph as a ``merged_from`` edge (``name`` and ``with``, not ``undone`` by a writer), or the pairs of a file the
  caller names. The result says which.
- Decoys, of the kinds the true pairs have. Shuffled: the two names of a true pair are broken up and each name is
  paired with a name of another true pair. Random: two different entities of one kind, drawn at random.
- For each cosine from LOW to HIGH, STEP apart, the share of true pairs and the share of decoys at or above it. The
  proposed threshold is the lowest one whose true share is at least RATIO times its decoy share (the larger of the
  two kinds of decoy) and not zero.

No model is called but the embedder (bge-m3 by default); the same graph and the same seed give the same numbers.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Sequence

LOW = 0.70
HIGH = 0.95
STEP = 0.025
RATIO = 3.0
DECOYS = 4  # decoys of each kind for each true pair
MERGE_REL = "merged_from"
ENTITY_PREFIX = "entity:"

Pair = tuple[str, str, str]  # (kind, name, name)


class CalibrateError(Exception):
    pass


def thresholds() -> list[float]:
    count = round((HIGH - LOW) / STEP)
    return [round(LOW + i * STEP, 3) for i in range(count + 1)]


def entity_names(view) -> dict[str, list[str]]:
    """kind -> sorted names of the entity nodes of ``view``."""
    out: dict[str, set[str]] = defaultdict(set)
    for n in view.snap.nodes:
        if n["id"].startswith(ENTITY_PREFIX) and n["props"].get("deprecated") is None:
            out[n["kind"]].add(n["name"])
    return {k: sorted(v) for k, v in sorted(out.items())}


def merged_pairs(view) -> list[Pair]:
    """The (kind, name, name) of each merge the model decided and no writer undid, once, sorted."""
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
    """(shuffled, random): pairs that are none of ``true``, of the kinds the true pairs have, from the seed."""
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
    """The cosine of each pair's two names, under ``embed``."""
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
    """The lowest threshold whose true share is not zero and at least ``ratio`` times the larger decoy share."""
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
