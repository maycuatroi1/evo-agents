"""The kg_* tools answered on the hub from the in-memory snapshot of a project's graph."""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime

from evo_agents.hub.srs.baseline import CODE_COMMENT, COMMIT, PLAN_COMPLETED, PULL_REQUEST, STEP_DONE, Evidence
from evo_agents.kg import freshness
from evo_agents.kg import settings as kg_settings
from evo_agents.kg import status as status_text
from evo_agents.kg.rank.explore import Explorer
from evo_agents.kg.serve.core import HANDLE_TTL, TOOLS, Session
from evo_agents.kg.serve.impact import IMPACT_STATUSES
from evo_agents.kg.serve.tool import Tool
from evo_agents.kg.serve.view import ANSWERS_NOTHING, ToolError
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.schema.policy import Label, Policy, audience_below

TOOL_NAMES = tuple(tool["name"] for tool in TOOLS)
MAX_HANDLES = 100
LATEST_COMMITS = 3
COMMITS_PAGE = 500
MAX_COMMITS_READ = 5_000
MAX_MENTIONS_READ = 500


class GraphUnavailable(Exception):
    pass


@dataclass(frozen=True)
class BuiltGraph:
    build_id: int
    sha256: str | None
    size: int | None
    content_hash: str
    nodes: int
    edges: int
    finished_at: datetime
    vectors: dict | None = field(default=None, compare=False)


@dataclass(frozen=True)
class HubProject:
    name: str


class HubSession(Session):
    def __init__(
        self,
        project: str,
        policy: Policy,
        ceiling: Label | None,
        sink: str,
        store: SnapshotView,
        graph: BuiltGraph,
        latest: BuiltGraph,
    ):
        super().__init__(None, sink)
        self.project = HubProject(project)
        self.policy = policy
        self.graph_store = store
        self.graph = graph
        self.latest = latest
        if ceiling is None:
            self.error = (
                f"nothing of project {project} is visible through sink {sink!r} with your grant: the sink is not "
                "declared in its knowledge.yaml (or clears a level its ladder lacks)"
            )
        else:
            self.clearance = (ceiling.level, ceiling.location)
            self.audience = ceiling.audience
        self.english = {}

    def _graph(self) -> SnapshotView:
        if self.graph_store.latest_ready() is None:
            raise ToolError(f"build {self.graph.build_id} of project {self.project.name} holds no ready graph")
        return self.graph_store

    def whole(self) -> bool:
        return audience_below(self.graph_store.top_audience(), self.audience)

    def recorded(self, summary: dict) -> dict:
        if not summary.get("ready") or not isinstance(self.graph.vectors, dict):
            return summary
        return {**summary, "coverage": {**(summary.get("coverage") or {}), "vectors": self.graph.vectors}}

    def within(self, summary: dict) -> dict:
        if not summary.get("ready") or self.whole():
            return summary
        self.graph_store.reader = self.audience
        seen = self.graph_store.seen()
        coverage = summary.get("coverage") or {}
        sources = [
            {"id": s["id"], "items": seen["items"].get(s["id"], 0)} if s["id"] in seen["audience"] else s
            for s in coverage.get("sources", [])
        ]
        stats = {k: v for k, v in (summary.get("stats") or {}).items() if k not in ("size", "top_audience")}
        kept = {k: summary[k] for k in ("ready", "build_id", "built_at", "content_hash")}
        counts = {k: seen[k] for k in ("nodes", "edges", "units")}
        vectors = coverage.get("vectors")
        coverage = {"sources": sources, "warnings": coverage.get("warnings", [])}
        if isinstance(vectors, dict):
            coverage["vectors"] = {k: vectors[k] for k in ("mode", "model", "error") if k in vectors}
        return {**kept, **counts, "coverage": coverage, "stats": stats}

    def counted(self, graph: BuiltGraph) -> BuiltGraph:
        b = self.graph_store.latest_ready()
        if b is None or self.whole():
            return graph
        self.graph_store.reader = self.audience
        seen = self.graph_store.seen()
        return replace(graph, nodes=seen["nodes"], edges=seen["edges"])

    def cleared(self, summary: dict) -> dict:
        if not summary.get("ready"):
            return summary
        assert self.clearance is not None, ANSWERS_NOTHING
        level, location = self.graph_store.top_label()
        if level > self.clearance[0] or location > self.clearance[1]:
            return {k: v for k, v in summary.items() if k not in ("coverage", "stats")}
        coverage = summary.get("coverage") or {}
        sources = []
        for src in coverage.get("sources", []):
            if self.policy.declares(src["id"]):
                label = self.policy.source_label(src["id"])
                shown = (label.level, label.location, label.integrity)
                if not self.visibility.label(shown):
                    sources.append({"id": src["id"], "withheld": True})
                    continue
                self.saw(shown)
            sources.append(src)
        whole = self.whole()
        self.saw((level, location, "U", self.graph_store.top_audience() if whole else frozenset()))
        return {**summary, "coverage": {**coverage, "sources": sources}}

    def node_kinds(self, ids: list[str]) -> dict[str, tuple[str, str]]:
        if self.error:
            raise ToolError(self.error)
        store = self.store()
        found = {}
        for node_id in dict.fromkeys(ids):
            n = self.lookup(store, node_id)
            if n is not None:
                found[node_id] = (n["id"], n["kind"])
        return found

    def unknown(self, ids: list[str], paths: list[str]) -> tuple[list[str], list[str], list[str]]:
        if self.error:
            raise ToolError(self.error)
        store = self.store()
        lacking, named = [], set()
        for node_id in ids:
            found = self.lookup(store, node_id)
            if found is None:
                lacking.append(node_id)
            elif found["kind"] in ("File", "Document"):
                named.add(found["id"])
        files = [found for found in store.path_nodes() if self.visibility.label(found["label"])] if paths else []
        held: dict[tuple, set[str]] = {}
        for found in files:
            held.setdefault((found["props"].get("repo"), found["props"]["path"]), set()).add(found["id"])
        bare: dict[str, set[str]] = {}
        for (_, path), nodes in held.items():
            bare.setdefault(path, set()).update(nodes)
        missing = []
        for path in paths:
            repo, sep, rest = path.partition(":")
            if sep and rest and (repo, rest) in held:
                named |= held[(repo, rest)]
            elif path in bare:
                named |= bare[path]
            else:
                missing.append(path)
        return lacking, missing, self._authors(store, sorted(named))

    def mentions(self, codes: list[str]) -> dict[str, list[Evidence]]:
        if self.error:
            raise ToolError(self.error)
        store = self.store()
        found: dict[str, list[Evidence]] = {}
        for code in codes:
            edges = store.edges_into(
                f"usecase:{code}", ("mentions",), IMPACT_STATUSES, self.clearance, limit=MAX_MENTIONS_READ
            )
            sources = store.nodes([edge["src"] for edge in edges if self.visibility.label(edge["label"])])
            found[code] = sorted(
                {
                    item
                    for node in sources.values()
                    if self.visibility.label(node["label"]) and (item := _evidence(node)) is not None
                },
                key=lambda item: (item.kind, item.ref),
            )
        return found

    def _authors(self, store: SnapshotView, file_ids: list[str]) -> list[str]:
        found: list[str] = []
        for file_id in file_ids:
            edges: list[dict] = []
            while len(edges) < MAX_COMMITS_READ:
                page = store.edges_into(
                    file_id, ("changes",), IMPACT_STATUSES, self.clearance, limit=COMMITS_PAGE, offset=len(edges)
                )
                edges += page
                if len(page) < COMMITS_PAGE:
                    break
            sources = [edge["src"] for edge in edges if self.visibility.label(edge["label"])]
            commits = [
                node
                for node in store.nodes(sources).values()
                if node["kind"] == "Commit" and self.visibility.label(node["label"])
            ]
            commits.sort(key=lambda node: (str(node["props"].get("time") or ""), node["id"]), reverse=True)
            for node in commits[:LATEST_COMMITS]:
                email = node["props"].get("author_email")
                if isinstance(email, str) and email and email not in found:
                    found.append(email)
        return found


def _evidence(node: dict) -> Evidence | None:
    props, kind = node["props"], node["kind"]
    if kind == "Plan" and props.get("steps") and props.get("done") == props.get("steps"):
        found = PLAN_COMPLETED
    elif kind == "PlanStep" and props.get("status") == "done":
        found = STEP_DONE
    elif kind == "Commit":
        found = COMMIT
    elif kind == "PullRequest" and props.get("status") == "merged":
        found = PULL_REQUEST
    elif kind == "File":
        found = CODE_COMMENT
    else:
        return None
    return Evidence(found, node["id"], str(node.get("name") or "")[:120])


class HubStatus(Tool):
    name = "kg_status"

    session: HubSession

    def run(self) -> tuple[str, dict]:
        session = self.session
        clr = (session.policy.level_name(session.clearance[0]), session.policy.location_name(session.clearance[1]))
        summary = session.cleared(session.within(session.recorded(session.graph_store.summary())))
        coverage = summary.get("coverage") or {}
        hub_build = {
            "build_id": session.graph.build_id,
            "artifact_sha256": session.graph.sha256,
            "content_hash": session.graph.content_hash,
            "finished_at": session.graph.finished_at.isoformat(),
            "latest": session.graph.build_id == session.latest.build_id,
        }
        lines = [
            f"sink {session.sink}: clearance {clr[0]}/{clr[1]}",
            f"project {session.project.name} on the hub: build {session.graph.build_id} finished "
            f"{hub_build['finished_at']}, {summary.get('nodes', 0)} nodes, {summary.get('edges', 0)} edges, "
            f"{summary.get('units', 0)} units, content {session.graph.content_hash}",
        ]
        if not hub_build["latest"]:
            behind = "its graph is not loaded yet; this is the newest graph loaded"
            lines.append(f"note: build {session.latest.build_id} is newer, but {behind}")
        for src in coverage.get("sources", []):
            if src.get("withheld"):
                lines.append(f"  {src['id']:<22} withheld: above the clearance of this sink")
                continue
            if "mentions" not in src:
                lines.append(f"  {src['id']:<22} {src['items']:>6} items you can read")
                continue
            read = f", read {freshness.describe(src['read'])}" if isinstance(src.get("read"), dict) else ""
            refs = f", refs {src.get('refs_resolved', 0)}/{src['refs']} resolved" if src.get("refs") else ""
            lines.append(
                f"  {src['id']:<22} {src['items']:>6} items, mentions {src['resolved']}/{src['mentions']}"
                f" ({src['resolved_ratio']:.0%}), {src['dangling']} dangling{refs}{read}"
            )
            if src.get("code"):
                lines.append(f"    {status_text.code_line(src['code'])}")
        if "clusters" in coverage:
            lines.append(status_text.cluster_line(coverage["clusters"]))
        multiple = coverage.get("multiple_definitions")
        if multiple is not None:
            multiple = {**multiple, "hint": status_text.DERIVED_FROM_HINT if multiple["codes"] else None}
            lines += status_text.multiple_lines(multiple)
        lines += [f"warning: {w}" for w in coverage.get("warnings", [])]
        status = {
            "project": session.project.name,
            "backend": "hub",
            "ok": bool(summary.get("ready")),
            "hub_build": hub_build,
            "graph": summary,
            "warnings": coverage.get("warnings", []),
            "multiple_definitions": multiple,
            "reads": freshness.reads(coverage),
            "sink": {"id": session.sink, "clearance": {"level": clr[0], "location": clr[1]}},
            "summary": session.project.name,
        }
        opened = _file_report(session.graph.build_id)
        if opened is not None:
            status["file"] = opened
        return "\n".join(lines), status


def _file_report(build_id: int) -> dict | None:
    from evo_agents.hub.kg.serve.coordinator import FileCoordinator

    coordinator = FileCoordinator.api
    project_id = None if coordinator is None else coordinator.project_of(build_id)
    return None if coordinator is None or project_id is None else coordinator.report(project_id)


HubSession.tools = Session.tools.with_(HubStatus)


@dataclass
class Lent:
    handles: dict[str, tuple]
    given: Counter


class Handles:
    def __init__(self, ttl: float = HANDLE_TTL, limit: int = MAX_HANDLES):
        self.ttl = ttl
        self.limit = limit
        self._lock = threading.Lock()
        self._owned: dict[tuple, dict[str, tuple]] = {}
        self._given: dict[tuple, tuple[float, Counter]] = {}

    def call(self, session: Session, owner: tuple, name: str, arguments: dict) -> dict:
        lent = self.lend(owner, name, arguments)
        session.handles, session.given = lent.handles, lent.given
        result = session.call(name, arguments)
        self.take_back(owner, name, arguments, Lent(session.handles, session.given))
        return result

    def lend(self, owner: tuple, name: str, arguments: dict) -> Lent:
        handle = arguments.get("handle") if name == "kg_more" else None
        with self._lock:
            mine = self._owned.get(owner, {})
            now = time.monotonic()
            for key in [key for key, (made, *_) in mine.items() if now - made > self.ttl]:
                del mine[key]
            lent = {handle: mine[handle]} if isinstance(handle, str) and handle in mine else {}
            for key in [key for key, (made, _) in self._given.items() if now - made > self.ttl]:
                del self._given[key]
            return Lent(lent, Counter(self._given.get(owner, (0.0, Counter()))[1]))

    def take_back(self, owner: tuple, name: str, arguments: dict, lent: Lent) -> None:
        handle = arguments.get("handle") if name == "kg_more" else None
        with self._lock:
            mine = self._owned.setdefault(owner, {})
            if isinstance(handle, str) and handle not in lent.handles:
                mine.pop(handle, None)
            mine.update(lent.handles)
            for key in sorted(mine, key=lambda k: mine[k][0])[: max(len(mine) - self.limit, 0)]:
                del mine[key]
            if not mine:
                del self._owned[owner]
            if lent.given and (owner in self._given or len(self._given) < self.limit):
                self._given[owner] = (time.monotonic(), lent.given)


class WholeSession(HubSession):
    def _envelope(self, text: str, data: dict, held: frozenset[str] | None = None) -> dict:
        return {"structuredContent": data}


Snapshotted = tuple[SnapshotView, BuiltGraph]


@contextmanager
def reading(project: str, snapshot: Snapshotted | None) -> Iterator[Snapshotted]:
    if snapshot is None:
        raise GraphUnavailable(f"no graph of project {project} is held on this hub yet; try again shortly")
    yield snapshot


@dataclass(frozen=True)
class UnknownRefs:
    ids: tuple[str, ...]
    paths: tuple[str, ...]
    why: str | None = None
    authors: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReadScope:
    project: str
    policy: Policy
    ceiling: Label | None
    sink: str
    graphs: list[BuiltGraph]
    snapshot: Snapshotted | None = None
    english: dict[str, str] = field(default_factory=dict)

    def session(self, opened: SnapshotView, graph: BuiltGraph, kind: type[HubSession] | None = None) -> HubSession:
        session = (kind or HubSession)(
            self.project, self.policy, self.ceiling, self.sink, opened, graph, self.graphs[0]
        )
        session.english = dict(self.english)
        return session

    def answer(
        self,
        handles: Handles,
        owner: tuple,
        tool: str,
        arguments: dict,
        explore: bool = False,
        tuning: kg_settings.Tuning | None = None,
        whole: bool = False,
        named_graphs: dict[str, frozenset[str]] | None = None,
    ) -> dict:
        with reading(self.project, self.snapshot) as (opened, graph):
            session = self._asking(opened, graph, explore, tuning, whole, named_graphs)
            return handles.call(session, owner, tool, arguments)

    def answer_lent(
        self,
        lent: Lent,
        tool: str,
        arguments: dict,
        explore: bool = False,
        tuning: kg_settings.Tuning | None = None,
        whole: bool = False,
        named_graphs: dict[str, frozenset[str]] | None = None,
    ) -> tuple[dict, Lent]:
        with reading(self.project, self.snapshot) as (opened, graph):
            session = self._asking(opened, graph, explore, tuning, whole, named_graphs)
            session.handles, session.given = lent.handles, lent.given
            result = session.call(tool, arguments)
            return result, Lent(session.handles, session.given)

    def _asking(
        self,
        opened: SnapshotView,
        graph: BuiltGraph,
        explore: bool,
        tuning: kg_settings.Tuning | None,
        whole: bool,
        named_graphs: dict[str, frozenset[str]] | None,
    ) -> HubSession:
        if tuning is not None:
            opened.tuning = tuning
        session = self.session(opened, graph, WholeSession if whole else HubSession)
        session.explorer = Explorer() if explore else None
        session.named_graphs = dict(named_graphs or {})
        return session

    def mentioning(self, codes: list[str]) -> dict[str, list[Evidence]]:
        with reading(self.project, self.snapshot) as (opened, graph):
            return self.session(opened, graph).mentions(codes)

    def node_kinds(self, ids: list[str]) -> dict[str, tuple[str, str]]:
        with reading(self.project, self.snapshot) as (opened, graph):
            return self.session(opened, graph).node_kinds(ids)

    def unknown(self, ids: list[str], paths: list[str]) -> UnknownRefs:
        with reading(self.project, self.snapshot) as (opened, graph):
            try:
                lacking, missing, authors = self.session(opened, graph).unknown(ids, paths)
            except ToolError as exc:
                return UnknownRefs(tuple(ids), tuple(paths), str(exc))
        return UnknownRefs(tuple(lacking), tuple(missing), None, tuple(authors))

    def read_labelled(self, read):
        with reading(self.project, self.snapshot) as (opened, _):
            if self.ceiling is not None:
                opened.reader = self.ceiling.audience
            return read(opened, None if self.ceiling is None else (self.ceiling.level, self.ceiling.location))
