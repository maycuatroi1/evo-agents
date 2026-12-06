"""What the entities step does with all the answers of a build at once: one node for the names of one entity,
an edge to the code an entity names, and an edge between two entities that mean the same (docs/kg-strategies.md)."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from evo_agents.kg.memo import Stage
from evo_agents.kg.protocol import canonical_json, sha256

SYNONYM_REL = "synonym_of"
CODE_REL = "refers_to"
CODE_KINDS = ("Symbol", "File")
DEFAULT_SYNONYM_THRESHOLD = 0.8
SYNONYM_NEIGHBOURS = 10
SYNONYM_VERSION = "1"
SYNONYM_STAGE = "entity_synonyms"
SYNONYMS = Stage(SYNONYM_STAGE, SYNONYM_VERSION)
CASE_CONF = 0.9
MAX_KEY = 80
_WORD = re.compile(r"[a-z0-9]+")
_FOLD = str.maketrans({"đ": "d", "Đ": "D"})


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.translate(_FOLD))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def key(name: str) -> str:
    return "-".join(_WORD.findall(fold(name)))[:MAX_KEY].strip("-")


def singulars(k: str) -> list[str]:
    head, _, last = k.rpartition("-")
    if len(last) < 4 or not last.isalpha():
        return []
    out = []
    if last.endswith("ies"):
        out.append(last[:-3] + "y")
    if last.endswith("es"):
        out.append(last[:-2])
    if last.endswith("s") and not last.endswith(("ss", "us", "is")):
        out.append(last[:-1])
    return [f"{head}-{w}" if head else w for w in out]


def code_key(name: str) -> str:
    text = fold(name).strip().strip("`").strip()
    return text[:-2] if text.endswith("()") else text


def entity_id(kind: str, k: str) -> str:
    return f"entity:{kind}:{k}"


@dataclass(frozen=True)
class Stated:
    kind: str
    name: str
    aliases: tuple[str, ...]
    conf: float
    item: str
    rank: tuple = ()


@dataclass
class Groups:
    of: dict[tuple[str, str], str] = field(default_factory=dict)
    name: dict[str, str] = field(default_factory=dict)
    kind: dict[str, str] = field(default_factory=dict)
    names: dict[str, list[str]] = field(default_factory=dict)
    conf: dict[str, float] = field(default_factory=dict)
    merged: int = 0

    def id_of(self, kind: str, name: str) -> str | None:
        return self.of.get((kind, key(name)))


def group(stated: list[Stated], joins=()) -> Groups:
    roots = _roots(stated, joins)
    members: dict[tuple, list[Stated]] = defaultdict(list)
    for s in stated:
        members[roots[(s.kind, key(s.name))]].append(s)
    counts = Counter((s.kind, s.name) for s in stated)
    out = Groups()
    node_of_root = {}
    for root in sorted(members):
        ss = members[root]
        best = min(ss, key=lambda s: (s.rank, -counts[(s.kind, s.name)], s.name))
        nid = entity_id(best.kind, key(best.name))
        node_of_root[root] = nid
        out.name[nid] = best.name
        out.kind[nid] = best.kind
        out.names[nid] = sorted({s.name for s in ss} | {a for s in ss for a in s.aliases})
        out.conf[nid] = max(s.conf for s in ss)
        out.merged += len({s.name for s in ss}) - 1
    for k, root in roots.items():
        out.of[k] = node_of_root.get(root) or ""
    out.of = {k: v for k, v in out.of.items() if v}
    return out


def _roots(stated: list[Stated], joins) -> dict[tuple[str, str], tuple[str, str]]:
    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for s in stated:
        k = (s.kind, key(s.name))
        find(k)
        for alias in s.aliases:
            if key(alias):
                union(k, (s.kind, key(alias)))
    for a, b in joins:
        if a in parent and b in parent:
            union(a, b)
    for kind, k in sorted(parent):
        for other in singulars(k):
            if (kind, other) in parent:
                union((kind, k), (kind, other))
    return {k: find(k) for k in list(parent)}


def code_index(facts_by_item: dict[str, list[dict]]) -> tuple[dict[str, list[str]], dict[str, str]]:
    index: dict[str, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    for facts in facts_by_item.values():
        for f in facts:
            if f.get("t") == "node" and f.get("kind") in CODE_KINDS:
                names[f["id"]] = f["name"]
                for text in (f["id"], f["name"]):
                    if isinstance(text, str) and text:
                        index[code_key(text)].add(f["id"])
    return {k: sorted(v) for k, v in index.items()}, names


def code_link(names: list[str], index: dict[str, list[str]]) -> tuple[str | None, str | None, bool]:
    found: dict[str, str] = {}
    ambiguous = False
    for name in sorted(names):
        forms = [name]
        if "." in name:
            parts = name.split(".")
            forms += [".".join(parts[-2:]), parts[-1]]
        for form in dict.fromkeys(forms):
            ids = index.get(code_key(form)) or []
            if len(ids) == 1:
                found.setdefault(ids[0], name)
                break
            if len(ids) > 1:
                ambiguous = True
                break
    if len(found) == 1:
        ((nid, name),) = found.items()
        return nid, name, False
    return None, None, ambiguous or len(found) > 1


class _Offline(Exception):
    pass


def synonyms(
    groups: Groups, settings, memo, cache, threshold: float, *, offline: bool = False
) -> tuple[list[list], str]:
    if settings is None or not settings.indexes:
        return [], "off: the graph has no vectors"
    items = sorted((groups.kind[nid], nid, groups.name[nid]) for nid in groups.name)
    if len(items) < 2:
        return [], "ok"
    inputs = {
        "model": settings.model,
        "threshold": repr(float(threshold)),
        "names": sha256(canonical_json(items)),
    }

    def task():
        if offline:
            raise _Offline
        return _pairs(items, settings.model, cache, float(threshold))

    from evo_agents.kg.rank.semantic import SemanticUnavailable

    try:
        pairs, _ = SYNONYMS.run(memo, inputs, task)
    except _Offline:
        return [], "offline: the memo holds no pairs for these names"
    except SemanticUnavailable as exc:
        return [], f"unavailable: {str(exc)[:200]}"
    return pairs, "ok"


def _pairs(items: list[tuple[str, str, str]], model: str, cache, threshold: float) -> list[list]:
    from evo_agents.kg.rank import semantic

    np = semantic._numpy()
    texts = [name for _, _, name in items]
    digests = [semantic.text_digest(model, t) for t in texts]
    cache = cache if cache is not None else semantic.MemoryCache()
    held = cache.get(model, sorted(set(digests)))
    todo = sorted({d: t for d, t in zip(digests, texts, strict=True) if d not in held}.items())
    if todo:
        embedder = semantic.embedder(model)
        for start in range(0, len(todo), semantic.BATCH * 8):
            part = todo[start : start + semantic.BATCH * 8]
            vectors = embedder.embed([t for _, t in part])
            fresh = [(d, np.asarray(v, dtype=np.float32).tobytes()) for (d, _), v in zip(part, vectors, strict=True)]
            held.update(fresh)
            cache.put(model, fresh)
    out: list[list] = []
    by_kind: dict[str, list[int]] = defaultdict(list)
    for i, (kind, _, _) in enumerate(items):
        by_kind[kind].append(i)
    for kind in sorted(by_kind):
        rows = by_kind[kind]
        if len(rows) < 2:
            continue
        m = np.stack([_vector(np, held[digests[i]]) for i in rows])
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        m = m / np.where(norms == 0, 1.0, norms)
        near: dict[int, list[tuple[float, int]]] = defaultdict(list)
        for start in range(0, len(rows), 512):
            scores = m[start : start + 512] @ m.T
            for a in range(scores.shape[0]):
                i = start + a
                for j in np.nonzero(scores[a] >= threshold)[0].tolist():
                    if j != i:
                        near[i].append((round(float(scores[a][j]), 4), j))
        chosen: set[tuple[int, int]] = set()
        for i, found in near.items():
            for _cos, j in sorted(found, key=lambda x: (-x[0], x[1]))[:SYNONYM_NEIGHBOURS]:
                chosen.add((min(i, j), max(i, j)))
        for i, j in sorted(chosen):
            a, b = items[rows[i]][1], items[rows[j]][1]
            cos = round(float(m[i] @ m[j]), 4)
            out.append([min(a, b), max(a, b), cos])
    return sorted(out)


def _vector(np, data: bytes):
    return np.frombuffer(data, dtype=np.float32)


__all__ = ["CODE_REL", "SYNONYM_REL", "Groups", "Stated", "code_index", "code_link", "group", "key", "synonyms"]
