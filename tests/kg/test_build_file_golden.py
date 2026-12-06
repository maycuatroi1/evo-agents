from __future__ import annotations

import dataclasses
import json
import os
import random
import struct
import zlib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

evo_kgcore = pytest.importorskip("evo_kgcore")
np = pytest.importorskip("numpy")

from evo_agents.hub.kg.serve.graph import BuiltGraph, HubSession  # noqa: E402
from evo_agents.kg import settings as kg_settings  # noqa: E402
from evo_agents.kg.buildfile.view import BuildFile  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.rank import semantic  # noqa: E402
from evo_agents.kg.snapshot.rows import StoreRows  # noqa: E402
from evo_agents.schema.policy import Label, Policy  # noqa: E402
from tests.kg import built  # noqa: E402
from tests.kg.hub_graph import search_tuning  # noqa: E402
from tests.kg.test_audience import BOTH, C5, ITEMS, OUTSIDER, make  # noqa: E402
from tests.kg.test_snapshot_fast import OPS, WORDS, edge, graph, node, text  # noqa: E402
from tests.kg.test_store import make_searchable  # noqa: E402
from tests.kg.test_walk import entity_project, hide, walk_on  # noqa: E402

GOLDEN = Path(__file__).parent / "golden" / "kg_search"
RECORD_ENV = "EVO_KG_RECORD_GOLDEN"
RECORD = f"{RECORD_ENV}=1 pytest tests/kg/test_build_file_golden.py::test_kg_search_matches_golden"
KEPT = ("mentioned_by", "entities", "code", "uncovered")
FAKE, DIM = "fake/hashed", 32
CHAT_42 = '["chat:42"]'
GUARDS = json.dumps(
    [
        {"aud": ["chat:41"], "int": "U", "loc": 0, "lvl": 0, "props": {"path": "src/ledger/shared.md"}},
        {"aud": ["chat:42"], "int": "U", "loc": 0, "lvl": 1, "props": {"path": "src/ledger/shared.md", "v": 2}},
    ]
)
WALK = {"walk": True, "entity_code": True}
QUERIES = (
    "GraphBuilder",
    "graph builder",
    "buildgraph",
    "where does the hub build the knowledge graph on tuesdays",
    "đồ thị",
    "do thi",
    "duong ong",
    "search",
    "KB-01",
    "guide",
    "search.py",
    "app/search.py",
    "server",
)


@dataclasses.dataclass(frozen=True)
class Reader:
    name: str
    sink: str
    clearance: tuple[int, int]
    audience: frozenset[str] = frozenset()
    tuning: dict | None = None


@dataclasses.dataclass
class Graph:
    project: str
    policy: Policy
    rows: StoreRows
    build: int
    readers: tuple[Reader, ...]
    queries: tuple[str, ...]
    tuning: kg_settings.Tuning = kg_settings.DEFAULT

    def tuned(self, reader: Reader) -> kg_settings.Tuning:
        return self.tuning if reader.tuning is None else kg_settings.of(reader.tuning, self.tuning)

    def answer(self, view, reader: Reader, query: str) -> dict:
        found = BuiltGraph(self.build, None, None, self.rows.content_hash, 0, 0, datetime(2026, 12, 1, tzinfo=UTC))
        ceiling = Label(*reader.clearance, "U", frozenset({self.project}), reader.audience)
        session = HubSession(self.project, self.policy, ceiling, reader.sink, view, found, found)
        said = session.call("kg_search", {"query": query, "limit": 10})
        assert not said.get("isError"), said
        data = said["structuredContent"]
        return {
            "results": [n["id"] for n in data["results"]],
            "text": said["content"][0]["text"],
            **{k: data[k] for k in KEPT},
        }

    def answers(self, opened: Callable) -> dict:
        return {
            r.name: {q: self.answer(opened(tuning=self.tuned(r)), r, q) for q in self.queries} for r in self.readers
        }


def from_project(project, readers: tuple[Reader, ...], queries: tuple[str, ...]) -> Graph:
    held = built.HELD[project.root]
    return Graph(project.name, project.policy, held.rows, held.number, readers, queries, search_tuning(project))


def searchable(tmp_path, kg_env, monkeypatch) -> Graph:
    project = make_searchable(tmp_path, kg_env, app_level="customer")
    built.sync_build(project)
    readers = (Reader("cli", "cli", (2, 0)), Reader("agent", "agent", (1, 0)), Reader("wide", "wide", (2, 0)))
    named = ("usecase:KB-01", "app:file:app/search.py", "symbol:app:app/server.py::Server.handle")
    return from_project(project, readers, (*QUERIES, *named, "rank_results", "KB-02 server"))


def entities(tmp_path, kg_env, monkeypatch) -> Graph:
    project = entity_project(tmp_path, kg_env)
    walk_on(project)
    kg_settings.write(project.root, kg_settings.of({"entity_code": True}, kg_settings.read(project.root)))
    built.sync_build(project)
    hide(project, nodes=("app:file:docs/beta/tail.md#tail",))
    readers = (Reader("cli", "cli", (2, 0)), Reader("agent", "agent", (1, 0)))
    return from_project(project, readers, ("zephyr launcher", "Quasar", "comet tail", "engine", "search"))


def chats(tmp_path, kg_env, monkeypatch) -> Graph:
    project = make(tmp_path, kg_env, json.loads(json.dumps(ITEMS)))
    readers = (
        Reader("nobody", "agent", (1, 0)),
        Reader("outsider", "agent", (1, 0), OUTSIDER),
        Reader("chat-5", "agent", (1, 0), frozenset({C5})),
        Reader("both", "agent", (1, 0), BOTH),
    )
    return from_project(project, readers, ("kiwi rollout", "search service", "kiwi", "mango", "release plan", "K-7"))


class Hashed(semantic.Embedder):
    name, dim = FAKE, DIM

    def embed(self, texts):
        out = []
        for said in texts:
            v = np.zeros(DIM, dtype=np.float32)
            for word in said.lower().split():
                v[zlib.crc32(word.encode()) % DIM] += 1.0
            norm = np.linalg.norm(v)
            out.append(v / norm if norm else v)
        return out


def _raised(row: tuple, level: int) -> tuple:
    return (*row[:6], level, *row[7:])


def generated_rows() -> StoreRows:
    rnd = random.Random(11)
    base = graph(files=80, per_file=3, calls=240, seed=5)
    nodes = [_raised(n, 1) if n[1] == "Symbol" and i % 5 == 0 else n for i, n in enumerate(base.nodes)]
    edges, keyed = list(base.edges), list(base.keyed)
    files = sorted(n[0] for n in nodes if n[1] == "File")
    symbols = sorted(n[0] for n in nodes if n[1] == "Symbol")

    def linked(src: str, rel: str, dst: str, aud: str | None = None, conf: float = 1.0, status: str = "parsed"):
        row = edge(src, rel, dst, len(edges))
        edges.append((*row[:5], status, conf, *row[7:10], aud, None))

    for i in range(18):
        mid = f"plugin.chats:message:{i:03d}"
        aud = OPS if i % 3 else CHAT_42
        nodes.append(node(mid, "ChatMessage", f"#{i} alice", {"chat": 41 if i % 3 else 42}, aud))
        keyed.append((mid, (mid, "ChatMessage", f"#{i} alice", "", text(rnd, 20), aud)))
        linked(mid, "mentions", rnd.choice(files), aud)
    for k, word in enumerate(WORDS[:8]):
        eid = f"entity:Concept:{word}"
        nodes.append(node(eid, "Concept", word, {}))
        keyed.append((eid, (eid, "Concept", word, "", f"{word} concept of the {WORDS[k + 8]}")))
        for f in rnd.sample(files, 4):
            linked(f, "mentions", eid, conf=0.9, status="extracted")
        for s in rnd.sample(symbols, 2):
            linked(eid, "implemented_by", s, conf=0.8, status="resolved")
    shared = "lumen-docs:file:src/ledger/shared.md"
    nodes.append(node(shared, "Document", "shared.md", {"path": "src/ledger/shared.md"}, OPS, GUARDS))
    aliased = {files[4]: ["ledger-handbook", "doc:ledger-handbook"], symbols[9]: ["ledger-handbook"]}
    nodes = [(*n[:9], json.dumps(aliased[n[0]]), *n[10:]) if n[0] in aliased else n for n in nodes]
    both = '[["chat:41"],["chat:42"]]'
    keyed.append((shared, (shared, "Document", "shared ledger", "src/ledger/shared.md", text(rnd), both)))
    linked(shared, "mentions", files[3])
    code = {
        f: f"def ship_{i}(parcel):\n    return route(parcel, {WORDS[i % 16]!r})\n" for i, f in enumerate(files[:30])
    }
    embedder = Hashed()
    vectors = []
    for key, row in sorted(keyed):
        vector = embedder.embed([semantic.query_text(f"{row[2]} {row[4]}")])[0]
        vectors.append((key, row[0], row[1], row[5] if len(row) > 5 else None, struct.pack(f"<{DIM}e", *vector)))
    asked = tuple(sorted((rnd.choice(symbols), 0, 0, None, 1.4, f"{w} ledger") for w in WORDS[:5]))
    return dataclasses.replace(
        base,
        content_hash="sha256:generated",
        nodes=tuple(sorted(nodes)),
        edges=tuple(edges),
        keyed=tuple(sorted(keyed)),
        code=code,
        top=((1, 0), frozenset({"chat:41", "chat:42"})),
        vectors=tuple(vectors),
        vector_info={"model": FAKE, "dim": DIM, "mode": "on", "digest": "fixed"},
        asked=asked,
        asked_weight=0.4,
        summary={"ready": True, "build_id": 7},
    )


def generated(tmp_path, kg_env, monkeypatch) -> Graph:
    semantic.forget_models()
    monkeypatch.setitem(semantic.FACTORIES, FAKE, Hashed)
    policy = Policy(
        "lumen",
        {
            "policy": {
                "levels": ["public", "internal", "customer"],
                "sinks": [{"id": "agent", "kind": "agent-session", "clearance": {"level": "internal"}}],
            }
        },
    )
    everyone = frozenset({"chat:41", "chat:42"})
    readers = (
        Reader("full", "cli", (2, 0), everyone),
        Reader("ceiling", "agent", (0, 0)),
        Reader("audience", "agent", (1, 0), frozenset({"chat:41"})),
        Reader("full-walk", "cli", (2, 0), everyone, WALK),
        Reader("ceiling-walk", "agent", (0, 0), tuning=WALK),
        Reader("audience-walk", "agent", (1, 0), frozenset({"chat:41"}), WALK),
    )
    named = ("ledger-handbook", "doc:ledger-handbook", "lumen-api:file:src/shipment/mod_4.py", "entity:Concept:orbit")
    queries = (*WORDS[:5], "ledger invoice", "mod_3.py", "src/shipment/mod_4.py", "ship parcel route", "shared ledger")
    return Graph("lumen", policy, generated_rows(), 7, readers, (*queries, *named, "alice", "beacon concept"))


GRAPHS = {"searchable": searchable, "entities": entities, "chats": chats, "generated": generated}


def lines(answers: dict) -> str:
    rows = [{"reader": r, "query": q, **a} for r, held in answers.items() for q, a in held.items()]
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def golden_of(path: Path) -> dict:
    out: dict = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        out.setdefault(row.pop("reader"), {})[row.pop("query")] = row
    return out


def recorded(found: Graph) -> dict:
    from evo_agents.kg.snapshot.core import Snapshot

    snap = Snapshot.from_stored(found.rows, found.build)
    return found.answers(snap.view)


@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_kg_search_matches_golden(name, tmp_path, kg_env, monkeypatch):
    found = GRAPHS[name](tmp_path, kg_env, monkeypatch)
    path = GOLDEN / f"{name}.jsonl"
    if os.environ.get(RECORD_ENV):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(lines(recorded(found)), encoding="utf-8")
    opened = BuildFile.open(write(found.rows, tmp_path / "files"), build=found.build, summary=found.rows.summary)
    golden = golden_of(path)
    ours = found.answers(opened.view)
    assert sorted(golden) == sorted(r.name for r in found.readers), RECORD
    for reader in found.readers:
        assert sorted(golden[reader.name]) == sorted(found.queries), (name, reader.name, RECORD)
        for query in found.queries:
            assert ours[reader.name][query] == golden[reader.name][query], (name, reader.name, query, RECORD)
    semantic.forget_models()
