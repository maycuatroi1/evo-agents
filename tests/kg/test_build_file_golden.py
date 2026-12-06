from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import random
import re
import struct
import zlib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

evo_kgcore = pytest.importorskip("evo_kgcore")
np = pytest.importorskip("numpy")

from evo_agents.hub.kg.serve.graph import BuiltGraph, HubSession  # noqa: E402
from evo_agents.hub.kg.serve.web import WEB_SINK, GraphProblem, NotVisible, WebSession  # noqa: E402
from evo_agents.hub.kg.store import branch_scope  # noqa: E402
from evo_agents.kg import branch_ops  # noqa: E402
from evo_agents.kg import settings as kg_settings  # noqa: E402
from evo_agents.kg.buildfile.provenance import RowsProvenance  # noqa: E402
from evo_agents.kg.buildfile.view import BuildFile  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.grep import links as grep_links  # noqa: E402
from evo_agents.kg.rank import semantic  # noqa: E402
from evo_agents.kg.serve import core as serve_core  # noqa: E402
from evo_agents.kg.snapshot.rows import StoreRows  # noqa: E402
from evo_agents.kg.views import entities as kg_entity_graph  # noqa: E402
from evo_agents.kg.views import map as kg_map  # noqa: E402
from evo_agents.schema.policy import Label, Policy  # noqa: E402
from tests.kg import built  # noqa: E402
from tests.kg.hub_graph import search_tuning  # noqa: E402
from tests.kg.test_audience import BOTH, C5, ITEMS, OUTSIDER, make  # noqa: E402
from tests.kg.test_snapshot_fast import OPS, WORDS, edge, graph, node, text  # noqa: E402
from tests.kg.test_store import make_searchable  # noqa: E402
from tests.kg.test_walk import entity_project, hide, walk_on  # noqa: E402

GOLDEN = Path(__file__).parent / "golden" / "kg_search"
GOLDEN_TOOLS = GOLDEN.parent / "graph_tools"
GOLDEN_BRANCH = GOLDEN.parent / "branch_reads"
GOLDEN_READERS = GOLDEN.parent / "readers"
RECORD_ENV = "EVO_KG_RECORD_GOLDEN"
RECORD = f"{RECORD_ENV}=1 pytest tests/kg/test_build_file_golden.py"
WHEN = datetime(2026, 12, 1, tzinfo=UTC)
SMALL_CAP = 1500
MISSING = "nowhere:file:missing.py"
KEPT_CHARS = 400
SYMBOLS_READ = 40
HEAD_CHARS = 160
HANDLE = re.compile(r"\b[0-9a-f]{12}\b")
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

    def session(self, view, reader: Reader, kind: type[HubSession] = HubSession) -> HubSession:
        found = BuiltGraph(self.build, None, None, self.rows.content_hash, 0, 0, WHEN)
        ceiling = Label(*reader.clearance, "U", frozenset({self.project}), reader.audience)
        return kind(
            self.project, self.policy, ceiling, WEB_SINK if kind is WebSession else reader.sink, view, found, found
        )

    def answer(self, view, reader: Reader, query: str) -> dict:
        session = self.session(view, reader)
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


def plain(value):
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=_listed))


def _listed(value):
    if isinstance(value, frozenset | set):
        return sorted(value)
    raise TypeError(f"{type(value).__name__} is not JSON")


def said(result: dict) -> dict:
    content = (result.get("content") or [{}])[0]
    return plain(
        {
            "error": bool(result.get("isError")),
            "text": content.get("text"),
            "meta": content.get("_meta"),
            "data": result.get("structuredContent"),
        }
    )


def followed(session: HubSession, tool: str, arguments: dict) -> dict:
    first = session.call(tool, arguments)
    text = [(first.get("content") or [{}])[0].get("text", "")]
    handle = (first.get("structuredContent") or {}).get("handle")
    while handle:
        more = session.call("kg_more", {"handle": handle})
        text.append(more["content"][0]["text"])
        handle = handle if (more.get("structuredContent") or {}).get("remaining") else None
    return {"text": HANDLE.sub("<handle>", "\n".join(text)), "truncated": len(text) > 1}


def by_kind(rows: StoreRows) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for row in sorted(rows.nodes):
        found.setdefault(row[1], []).append(row[0])
    return found


def paths(rows: StoreRows) -> list[tuple[str | None, str]]:
    out = []
    for row in sorted(rows.nodes):
        props = json.loads(row[3] or "{}")
        if row[1] == "File" and props.get("path"):
            out.append((props.get("repo"), props["path"]))
    return out


def diff_of(path: str) -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,3 +1,4 @@\n one\n+two\n three\n four\n"


def tool_calls(found: Graph) -> list[tuple[str, dict]]:
    kinds, files = by_kind(found.rows), paths(found.rows)
    picked = [nid for kind in sorted(kinds) for nid in kinds[kind][:2]]
    symbols, file_ids = kinds.get("Symbol", [])[:2], kinds.get("File", [])[:2]
    calls: list[tuple[str, dict]] = [("kg_node", {"id": nid}) for nid in (*picked, MISSING)]
    calls += [("kg_context", {"query": q}) for q in found.queries[:3]]
    calls += [("kg_context", {"ids": picked[:3], "hops": 3}), ("kg_impact", {"ids": [*file_ids, *symbols]})]
    if files:
        calls.append(("kg_impact", {"paths": [f"{repo}:{path}" if repo else path for repo, path in files[:2]]}))
        calls.append(("kg_impact", {"diff": diff_of(files[0][1]), "depth": 3}))
    starts = kinds.get("PlanStep") or kinds.get("UseCase") or file_ids or picked
    calls += [("kg_path", {"from": starts[0]}), ("kg_path", {"from": picked[0], "to": picked[-1]})]
    return calls


def tool_answers(found: Graph, view, reader: Reader, monkeypatch) -> dict:
    out = {}
    for n, (tool, arguments) in enumerate(tool_calls(found)):
        out[f"{n:03d} {tool} {json.dumps(arguments, sort_keys=True)[:120]}"] = said(
            found.session(view, reader).call(tool, arguments)
        )
    with monkeypatch.context() as small:
        small.setattr(serve_core, "CAP_CHARS", SMALL_CAP)
        for tool, arguments in (("kg_context", {"query": found.queries[0], "budget_tokens": 8000}),):
            out[f"more {tool}"] = followed(found.session(view, reader), tool, arguments)
    return out


def _web(read) -> object:
    try:
        return plain(read())
    except (NotVisible, GraphProblem) as exc:
        return {"refused": type(exc).__name__, "why": str(exc)}


def web_answers(found: Graph, view, reader: Reader) -> dict:
    kinds = by_kind(found.rows)

    def page(read):
        return _web(lambda: read(found.session(view, reader, WebSession)))

    out = {name: page(read) for name, read in WEB_PAGES.items()}
    clusters = sorted(c["id"] for c in (out["cluster_map"].get("clusters") or []) if isinstance(c, dict))
    out.update({f"cluster {cid}": page(lambda s, cid=cid: s.cluster(cid)) for cid in clusters[:4]})
    entities = [n["id"] for n in (out["entities"].get("nodes") or [])][:2]
    for eid in entities:
        out[f"entity {eid}"] = page(lambda s, eid=eid: s.entity(eid))
        out[f"around {eid}"] = page(lambda s, eid=eid: s.entities_around(eid, 2, 20, code=True))
    relations = [e["id"] for e in (out["entities"].get("edges") or [])][:2]
    out.update({f"relation {rid}": page(lambda s, rid=rid: s.relation(rid)) for rid in relations})
    for nid in [ids[0] for _, ids in sorted(kinds.items())][:4]:
        out[f"neighbourhood {nid}"] = page(lambda s, nid=nid: s.neighbourhood(nid, 2, 40, group=3))
        out[f"node {nid}"] = page(lambda s, nid=nid: s.node(nid))
    edges = [(e[1], e[2], e[3]) for e in sorted(found.rows.edges)[:6]] + [("a", "mentions", "b")]
    nodes = [*[ids[0] for ids in kinds.values()], "nowhere"]
    out["decision subjects"] = page(lambda s: {repr(k): v for k, v in s.decision_subjects(nodes, edges).items()})
    return out


WEB_PAGES = {
    "kinds": lambda s: s.kinds(),
    "sources": lambda s: [{**read, "at": bool(read.get("at"))} for read in s.sources()],
    "shape": lambda s: s.shape(),
    "cluster_map": lambda s: s.cluster_map(),
    "whole": lambda s: s.whole_graph(),
    "review": lambda s: s.review(),
    "entities": lambda s: s.entities(code=True),
}


def grep_answers(found: Graph, view, reader: Reader) -> list[str]:
    files = dict(
        (n[0], (json.loads(n[3] or "{}").get("repo"), json.loads(n[3] or "{}").get("path"))) for n in found.rows.nodes
    )
    hits = []
    for file_id, code in sorted(found.rows.code.items())[:4]:
        key = files.get(file_id)
        if key and key[1]:
            hits += [(key, i + 1, line) for i, line in enumerate(code.splitlines()[:12])]
            hits.append((key, None, ""))
    view.reader = reader.audience
    return grep_links.link_lines(view, reader.clearance, hits)


def graph_answers(found: Graph, opened: Callable, monkeypatch) -> dict:
    monkeypatch.setattr(kg_map, "VIEWS", kg_map.ViewCache())
    monkeypatch.setattr(kg_entity_graph, "VIEWS", kg_map.ViewCache())
    out = {}
    for r in found.readers:
        tools = tool_answers(found, opened(r.audience, tuning=found.tuned(r)), r, monkeypatch)
        web = web_answers(found, opened(r.audience, tuning=found.tuned(r)), r)
        out[r.name] = {
            **{f"tool {key}": value for key, value in tools.items()},
            **{f"web {key}": value for key, value in web.items()},
            "grep": grep_answers(found, opened(r.audience, tuning=found.tuned(r)), r),
        }
    return out


def distinct_readers(found: Graph) -> list[Reader]:
    return list({(r.sink, r.clearance, r.audience): r for r in found.readers}.values())


def sampled_ids(rows: StoreRows) -> list[str]:
    kinds = by_kind(rows)
    return sorted(nid for kind, ids in kinds.items() for nid in (ids[:SYMBOLS_READ] if kind == "Symbol" else ids))


def reader_answers(found: Graph, opened: Callable) -> dict:
    out = {}
    ids = sampled_ids(found.rows)
    files = [path for _, path in paths(found.rows)][:6]
    for r in distinct_readers(found):
        view = opened(r.audience, tuning=found.tuned(r))
        nodes = {}
        for nid in ids:
            result = found.session(view, r).call("kg_node", {"id": nid})
            data = result.get("structuredContent") or {}
            meta = (result["content"][0].get("_meta") or {}).get("evo-agents/read") or {}
            entry = [
                data.get("label"),
                sorted((e["rel"], e["node"]) for e in data.get("out", [])),
                sorted((e["rel"], e["node"]) for e in data.get("in", [])),
                meta.get("results_read"),
            ]
            digest = hashlib.sha256(json.dumps(plain(entry), sort_keys=True).encode()).hexdigest()[:10]
            nodes[nid] = ("refused " if result.get("isError") else "read ") + digest
        session = found.session(view, r)
        kinds = session.node_kinds([*ids[:40], MISSING])
        unknown = session.unknown([*ids[:20], MISSING], [*files, "nowhere/missing.py"])
        codes = sorted({nid.split(":", 1)[1] for nid in ids if nid.startswith("usecase:")})
        mentions = session.mentions(codes)
        out[r.name] = plain(
            {
                **{f"node {nid}": entry for nid, entry in nodes.items()},
                "kinds": kinds,
                "unknown": [list(x) for x in unknown],
                "mentions": {k: [dataclasses.astuple(e) for e in v] for k, v in mentions.items()},
                "seen": {**view.seen(), "audience": sorted(view.seen()["audience"])},
                "degrees": view.degrees(ids, r.clearance),
            }
        )
    return out


def opened_file(found: Graph, tmp_path: Path, rows: StoreRows | None = None, summary: dict | None = None) -> BuildFile:
    rows = rows or found.rows
    return BuildFile.open(
        write(rows, tmp_path / "files"),
        build=found.build,
        summary=rows.summary if summary is None else summary,
        units={r[0]: tuple(r) for r in rows.units},
        provenance=RowsProvenance.of_rows(rows),
    )


def compact(value, most: int = KEPT_CHARS):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if len(text) <= most:
        return value
    return {"sha256": hashlib.sha256(text.encode()).hexdigest()[:24], "chars": len(text), "head": text[:HEAD_CHARS]}


def golden_lines(answers: dict) -> str:
    rows = [{"reader": r, "key": k, "value": compact(v)} for r, held in plain(answers).items() for k, v in held.items()]
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def checked(path: Path, ours: dict, recorded: Callable[[], dict]) -> None:
    if os.environ.get(RECORD_ENV):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(golden_lines(recorded()), encoding="utf-8")
    golden: dict = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        golden.setdefault(row["reader"], {})[row["key"]] = row["value"]
    ours = {r: {k: compact(v) for k, v in held.items()} for r, held in plain(ours).items()}
    assert sorted(golden) == sorted(ours), (path.name, RECORD)
    for reader in golden:
        assert sorted(golden[reader]) == sorted(ours[reader]), (path.name, reader, RECORD)
        for key in golden[reader]:
            assert ours[reader][key] == golden[reader][key], (path.name, reader, key, RECORD)


def golden_of(path: Path) -> dict:
    out: dict = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        out.setdefault(row.pop("reader"), {})[row.pop("query")] = row
    return out


def snapshot_of(found: Graph):
    from evo_agents.kg.snapshot.core import Snapshot

    return Snapshot.from_stored(found.rows, found.build)


def recorded(found: Graph) -> dict:
    return found.answers(snapshot_of(found).view)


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


@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_graph_tools_match_golden(name, tmp_path, kg_env, monkeypatch):
    found = GRAPHS[name](tmp_path, kg_env, monkeypatch)
    opened = opened_file(found, tmp_path)
    ours = graph_answers(found, opened.view, monkeypatch)
    checked(GOLDEN_TOOLS / f"{name}.jsonl", ours, lambda: graph_answers(found, snapshot_of(found).view, monkeypatch))
    semantic.forget_models()


@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_readers_see_what_they_saw(name, tmp_path, kg_env, monkeypatch):
    found = GRAPHS[name](tmp_path, kg_env, monkeypatch)
    opened = opened_file(found, tmp_path)
    checked(
        GOLDEN_READERS / f"{name}.jsonl",
        reader_answers(found, opened.view),
        lambda: reader_answers(found, snapshot_of(found).view),
    )
    semantic.forget_models()


def branch_ops_of(found: Graph) -> list[dict]:
    kinds = by_kind(found.rows)
    docs = kinds.get("Document") or kinds.get("File")
    renamed = (kinds.get("Symbol") or kinds.get("Section") or docs)[0]
    kinds_of = {row[0]: row[1] for row in found.rows.nodes}
    ops = [
        {"op": "node.put", "id": "concept:mango", "kind": "Concept", "name": "Mango pipeline", "props": {"lane": "b"}},
        {"op": "edge.put", "src": docs[0], "rel": "mentions", "dst": "concept:mango"},
        {"op": "node.put", "id": renamed, "kind": kinds_of[renamed], "name": "Kiwi orbit renamed"},
    ]
    keyed = [e for e in sorted(found.rows.edges) if e[1] != e[3] and e[0] == branch_ops.edge_id(e[1], e[2], e[3])]
    ops += [{"op": "edge.delete", "src": e[1], "rel": e[2], "dst": e[3]} for e in keyed[:1]]
    if len(docs) > 1:
        ops.append({"op": "node.delete", "id": docs[-1]})
    return [branch_ops.normalize(op) for op in ops]


def branch_calls(found: Graph) -> list[tuple[str, dict]]:
    kinds = by_kind(found.rows)
    docs = kinds.get("Document") or kinds.get("File")
    calls = [
        ("kg_search", {"query": q, "limit": 10}) for q in ("Mango pipeline", "kiwi orbit renamed", *found.queries[:4])
    ]
    calls += [("kg_node", {"id": nid}) for nid in ("concept:mango", docs[0], docs[-1])]
    calls += [("kg_context", {"query": "Mango pipeline"}), ("kg_impact", {"ids": ["concept:mango"]})]
    calls += [("kg_path", {"from": docs[0], "to": "concept:mango"})]
    return calls


def branch_answers(found: Graph, opened: Callable) -> dict:
    out = {}
    for r in found.readers:
        view = opened(r.audience, tuning=found.tuned(r))
        answers = {
            f"{n:03d} {tool} {json.dumps(arguments, sort_keys=True)[:120]}": said(
                found.session(view, r).call(tool, arguments)
            )
            for n, (tool, arguments) in enumerate(branch_calls(found))
        }
        answers["node page"] = _web(lambda r=r, view=view: found.session(view, r, WebSession).node("concept:mango"))
        out[r.name] = answers
    return out


BRANCHED = tuple(sorted(GRAPHS))


@pytest.mark.parametrize("name", BRANCHED)
def test_branch_reads_match_golden(name, tmp_path, kg_env, monkeypatch):
    found = GRAPHS[name](tmp_path, kg_env, monkeypatch)
    branch = branch_ops.apply(found.rows, branch_ops_of(found))
    change = branch_scope.delta(found.rows, branch, found.build)
    opened = opened_file(found, tmp_path, branch, change.summary)

    def recorded() -> dict:
        return branch_answers(found, snapshot_of(found).apply_changes(change).view)

    checked(GOLDEN_BRANCH / f"{name}.jsonl", branch_answers(found, opened.view), recorded)
    semantic.forget_models()
