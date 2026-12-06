"""The tier a change of the Curator gets on the hub besides what its kind and its paths give (``evo_agents.hub.tiers``):
what the project's knowledge graph knows of those paths, and what the pull request really does to knowledge.yaml.

``graph_view`` reads ``kg_impact`` of some paths in the project's latest graph through the project's hub sink: the files
their edits reach, and those it has no file for (``unmatched``). A proposal reads it as its review run's owner
(``evo_agents.hub.server.proposals``); the job curator.changes and a judge run's verdict read it as the owner of the
project's night shift (``impact_as_owner``), from the snapshot of the hub's tables (``GraphReader``).

``unknown_paths`` says, of each path, why the graph cannot tell what editing it reaches, which ``tiers.tier_of`` makes
at least tier 1: a path it has no file for; one the latest successful measure of the graph's health
(``evo_agents.hub.server.kg.routes.health``, its sources' ``off``) found missing from the graph, older in it than on the
default branch, or deleted from that branch, or a path of a source whose list of those the measure cut; and every path
while the graph of a project that has one cannot be read. A project without a graph on the hub gets none of these: its
tier stays what its kind and its paths give, as before the graph.

``pull_facts`` gathers, for a pull request, what the graph says of the paths it changes and, for a change of kind
``kg_source``, what it does to each knowledge.yaml at the root of its repo, read with the workers' App (contents: read)
at the pull request's merge base and at its head and compared key by key (``knowledge_diff.classify``); a file it cannot
read is kept as None, which the tier rules take as at least tier 1. ``retier`` gives the change's proposal its tier
again from the paths its diff touches with those facts: it only ever raises it, with the reasons, and a path the
charter protects still makes it tier 3. The pull request's knowledge.yaml facts stay on the change
(curator_changes.knowledge, schema 0057): a judge run of the change reads them (``judge_knowledge``), runs the checks
they name besides the plan's verify (``knowledge_diff.judge_checks``), and its verdict, whose paths give the tier again,
is judged against them; on GitLab, where the hub reads no pull request, a knowledge.yaml of a change of kind
``kg_source`` counts as not read.

``pull_facts`` also reads what the diff breaks for each protected file, or one of ``tiers.HARD_PATHS``, the graph says
it reaches (``read_api``, ``tier_of``'s ``api``): such a Python file of the pull request's repo at its head, and each
Python file of the diff it imports from at the merge base and at the head (``api_surface.reached_api``). A reached file
the hub cannot read that way (another repo's, a file GitHub refuses or does not hold, more than API_READS files to
read) counts as breaking, tier 3; a reached file that is no Python uses no name of the diff. These facts are not kept:
a judge run's verdict (``verdict_facts``) has the diff's paths and reads no file, so its reached files stay at most
tier 2 there, and the job reads them again from GitHub before it merges (``evo_agents.hub.server.changes.service.job``).

``retier`` also gives the tier the change merges with: tier 0 when its kind is one of ``tiers.REPLAY_KINDS``, the
diff edits a harness alone (``replay.harness_only``) and its replays won at the head of its pull request
(``replay_verdict``, ``replay.verdict``), unless a rule made it tier 3 (``tiers.replay_tier``); the proposal keeps the
tier its rules gave. A change made tier 3 by harness files the charter lists in ``evolve.evolvable_paths`` alone
(``tiers.Tier.evolvable``) merges at tier 0 too when that diff edits a harness alone, the Judge passed it (``judged``:
the change is judged and passed, or ``judged`` says the verdict being recorded passed) and its replays won.
``merge_tier`` is what the job takes a judged change at before it reads GitHub again: its proposal's tier, or 0 when
its replays won (for a tier 3 proposal, only when the Judge passed it and its paths are evolvable ones alone), with why
it waits for its owner otherwise.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import knowledge_diff, tiers
from evo_agents.hub import module_api as api_surface
from evo_agents.hub.curator import replay
from evo_agents.hub.kg.serve.graph import GraphUnavailable, Handles, ReadScope
from evo_agents.hub.server.changes.repository import tiers as store
from evo_agents.hub.server.forge.models.github import GitHubRefused
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)

GRAPH_DEPTH = 2  # hops of kg_impact a change's paths are followed
CACHE = "tiers"  # the directory of the hub's kg data (``kg_root``) the job's graphs are fetched into
UNREADABLE = "of the project could not be read now"
VERDICT_GRAPH_WAIT = 15.0  # seconds a judge's verdict waits for the graph, well inside the worker's 30 s timeout
API_READS = 40  # Python files of a diff read at both ends for the API rule; with more, the reached files count unread


@dataclass(frozen=True)
class GraphView:
    unmatched: frozenset[str]
    impacted: frozenset[tuple[str, str]]


def _view(result: dict) -> GraphView | None:
    data = result.get("structuredContent")
    if result.get("isError") or not isinstance(data, dict):
        return None
    reached = set()
    for item in data.get("impacted") or []:
        props = ((item or {}).get("node") or {}).get("props") or {}
        if isinstance(props.get("repo"), str) and isinstance(props.get("path"), str):
            reached.add((props["repo"], props["path"]))
    unmatched = {str(path) for path in data.get("unmatched") or []}
    return GraphView(frozenset(unmatched), frozenset(reached))


async def graph_view(request, owner: Principal, access: ProjectAccess, targets: list[str]) -> GraphView | None:
    if not targets:
        return None
    from evo_agents.hub.server import kg  # its routes import the plans and runs modules

    sink = access.rules.hub_sink.sink if access.rules.hub_sink else kg.CLI_SINK
    arguments = {"paths": targets, "depth": GRAPH_DEPTH}
    try:
        result = await kg.tool_result(
            request.app.state, owner, access.name, "kg_impact", arguments, sink, audience=frozenset()
        )
    except HTTPException as exc:
        log.info("no knowledge graph for the review", extra={"project": access.name, "status": exc.status_code})
        return None
    return _view(result)


@dataclass(frozen=True)
class GraphReader:
    blobs: object | None = None
    data_dir: Path | None = None

    @classmethod
    def at(cls, blobs, data_dir: Path | None) -> GraphReader:
        return cls(blobs, data_dir)


async def impact_as_owner(
    engine: AsyncEngine,
    project_id: int,
    targets: list[str],
    reader: GraphReader,
    *,
    owner_id: int | None = None,
    wait: float | None = None,
) -> GraphView | None:
    if not targets or reader.data_dir is None:
        return None
    from evo_agents.hub.kg.serve import snapshots as kg_snapshots
    from evo_agents.hub.server import kg
    from evo_agents.hub.server.kg.service.health import owner_access, snapshot_of

    async with engine.begin() as conn:
        row = await store.graph_owner(conn, project_id, owner_id)
        access = await owner_access(conn, row.owner_id, row.owner, row.project) if row is not None else None
        graphs = await kg.built_graphs(conn, project_id, kg.GRAPHS_TRIED) if access is not None else []
    if not graphs or access is None or row is None:
        return None
    sink = access.rules.hub_sink.sink if access.rules.hub_sink else kg.CLI_SINK
    ceiling = access.rules.ceiling(access.max_level, sink)
    arguments = {"paths": targets, "depth": GRAPH_DEPTH}
    owner = (row.owner_id, row.project)
    try:
        loading = kg_snapshots.shared(engine, project_id, graphs[0].build_id)
        if wait is not None:
            loading = asyncio.wait_for(asyncio.shield(asyncio.ensure_future(loading)), wait)
        snapshot = snapshot_of(await loading, graphs, ceiling)
        scope = ReadScope(row.project, access.rules.policy, ceiling, sink, graphs, snapshot)
        result = await asyncio.to_thread(scope.answer, Handles(), owner, "kg_impact", arguments)
    except GraphUnavailable as exc:
        log.info("the knowledge graph cannot be read for a tier", extra={"project": row.project, "why": str(exc)})
        return None
    except TimeoutError:
        log.warning("the knowledge graph still loads past a tier's wait", extra={"project": row.project, "wait": wait})
        return None
    return _view(result)


async def _has_graph(conn: AsyncConnection, project_id: int) -> bool:
    from evo_agents.hub.server.kg import built_graphs

    return bool(await built_graphs(conn, project_id, 1))


async def _measured_off(conn: AsyncConnection, project_id: int, paths: list[tuple[str, str]]) -> dict:
    row = await store.latest_measure(conn, project_id)
    body = row.body if row is not None and isinstance(row.body, dict) else {}
    found: dict[tuple[str, str], str] = {}
    for entry in body.get("sources") or []:
        off = entry.get("off") if isinstance(entry, dict) else None
        repo = entry.get("repo") if isinstance(off, dict) else None
        if not isinstance(repo, str):
            continue
        branch = f"{entry.get('default_branch') or 'the default branch'} at {str(entry.get('head') or '')[:12]}"
        when = f"its measure of {row.measured_at.isoformat(timespec='minutes')}"
        listed = {key: set(off.get(key) or []) for key in ("missing", "stale", "deleted")}
        for named, path in paths:
            if named != repo or (named, path) in found:
                continue
            if path in listed.get("missing", ()):
                found[(named, path)] = f"lacks {repo}:{path}, which {branch} has ({when})"
            elif path in listed.get("stale", ()):
                found[(named, path)] = f"holds {repo}:{path} older than {branch} has it ({when})"
            elif path in listed.get("deleted", ()):
                found[(named, path)] = f"holds {repo}:{path}, which {branch} deleted ({when})"
            elif off.get("cut") is True:
                found[(named, path)] = f"holds more files of {repo} off {branch} than {when} lists"
    return found


async def unknown_paths(
    conn: AsyncConnection, project_id: int, paths: list[tuple[str, str]], graph: GraphView | None
) -> dict[tuple[str, str], str]:
    if not paths:
        return {}
    if graph is None:
        return {key: UNREADABLE for key in paths} if await _has_graph(conn, project_id) else {}
    found = {(repo, path): f"has no file {repo}:{path}" for repo, path in paths if f"{repo}:{path}" in graph.unmatched}
    for key, why in (await _measured_off(conn, project_id, paths)).items():
        found.setdefault(key, why)
    return found


@dataclass(frozen=True)
class PullFacts:
    paths: tuple[str, ...] = ()
    impacted: tuple[tuple[str, str], ...] = ()
    unknown: dict = field(default_factory=dict)
    knowledge: dict | None = None
    api: dict | None = None


def named_paths(repo: str, paths: list[str]) -> list[tuple[str, str]]:
    named = set()
    for path in paths:
        normal = tiers.normalize_path(path)
        named.add((repo, normal if normal is not None else "(a path that is no repo path)"))
    return sorted(named)


async def _graph_facts(
    engine: AsyncEngine, change, named: list[tuple[str, str]], reader: GraphReader, wait: float | None = None
) -> tuple:
    targets = [f"{repo}:{path}" for repo, path in named]
    graph = await impact_as_owner(engine, change.project_id, targets, reader, wait=wait)
    async with engine.begin() as conn:
        unknown = await unknown_paths(conn, change.project_id, named, graph)
        kind = await store.proposal_kind(conn, change.proposal_id)
        charter = await store.charter_body(conn, change.project_id)
    protected = [item for item in charter.get("protected_paths") or [] if isinstance(item, str)]
    return tuple(sorted(graph.impacted)) if graph is not None else (), unknown, kind, protected


async def read_knowledge(app, target, repo: str, named: list[tuple[str, str]], *, base: str | None, head: str) -> dict:
    from evo_agents.hub.server.merge.service import pulls

    wanted = [path for name, path in named if name == repo and path in tiers.KNOWLEDGE_PATHS]
    if not wanted:
        return {}

    async def read(token: str) -> dict:
        merge_base = None
        if base is not None:
            merge_base = (await pulls.compare(app, token, target.owner, target.name, base, head)).get("merge_base")
        found = {}
        for path in wanted:
            if merge_base is None:
                found[f"{repo}:{path}"] = None
                continue
            before = await pulls.file_text(app, token, target.owner, target.name, path, merge_base)
            after = await pulls.file_text(app, token, target.owner, target.name, path, head)
            found[f"{repo}:{path}"] = knowledge_diff.classify(before, after).to_json()
        return found

    try:
        return await pulls.with_token(app, target.owner, target.name, "tree", read)
    except GitHubRefused as exc:
        log.info("knowledge.yaml of a pull request could not be read", extra={"repo": repo, "why": str(exc)})
        return dict.fromkeys((f"{repo}:{path}" for path in wanted), None)


def reached_files(named: list[tuple[str, str]], impacted, protected: list[str]) -> list[tuple[str, str]]:
    edited = set(named)
    return [
        (repo, path)
        for repo, path in impacted
        if (repo, path) not in edited
        and tiers.reach_glob(protected, repo, path) is not None
        and api_surface.module_of(path) is not None
    ]


def _users(source: str | None, edited: list[str]) -> list[str] | None:
    if source is None:
        return None
    try:
        return [
            path
            for path in edited
            if (module := api_surface.module_of(path)) and api_surface.used_names(source, module)
        ]
    except SyntaxError:
        return None


async def read_api(
    app, target, repo: str, paths: list[str], reached: list[tuple[str, str]], *, base: str | None, head: str
) -> dict:
    from evo_agents.hub.server.merge.service import pulls

    found: dict = dict.fromkeys(reached)
    here = [path for name, path in reached if name == repo]
    edited = sorted({path for path in paths if api_surface.module_of(path) is not None})
    if not edited:  # a diff of no Python file breaks no name
        return {key: [] for key in reached}
    if not here:
        return found

    async def read(token: str) -> dict:
        def text(path: str, ref: str):
            return pulls.file_text(app, token, target.owner, target.name, path, ref)

        compared = await pulls.compare(app, token, target.owner, target.name, base, head) if base else {}
        if compared.get("merge_base") is None:
            return {}
        sources = {path: await text(path, head) for path in here}
        users = {path: _users(source, edited) for path, source in sources.items()}
        wanted = sorted({item for used in users.values() for item in used or ()})
        if len(wanted) > API_READS:
            return {}
        changes = {path: (await text(path, compared["merge_base"]), await text(path, head)) for path in wanted}
        return {
            (repo, path): api_surface.reached_api({key: changes[key] for key in used}, source)
            for path in here
            if (used := users[path]) is not None and (source := sources[path]) is not None
        }

    try:
        return {**found, **await pulls.with_token(app, target.owner, target.name, "tree", read)}
    except GitHubRefused as exc:
        log.info("the API a pull request breaks could not be read", extra={"repo": repo, "why": str(exc)})
        return found


async def pull_facts(
    engine: AsyncEngine, app, change, target, paths: list[str], pull: dict, reader: GraphReader
) -> PullFacts:
    named = named_paths(change.repo, paths)
    impacted, unknown, kind, protected = await _graph_facts(engine, change, named, reader)
    base, head = (pull.get("base") or {}).get("sha"), (pull.get("head") or {}).get("sha") or change.head_sha
    knowledge = None
    if kind == tiers.KNOWLEDGE_KIND:
        knowledge = await read_knowledge(app, target, change.repo, named, base=base, head=head)
    reached = reached_files(named, impacted, protected)
    api = await read_api(app, target, change.repo, paths, reached, base=base, head=head) if reached else {}
    return PullFacts(tuple(paths), impacted, unknown, knowledge, api)


async def verdict_facts(engine: AsyncEngine, change, paths: list[str], reader: GraphReader) -> PullFacts:
    named = named_paths(change.repo, paths)
    impacted, unknown, kind, _ = await _graph_facts(engine, change, named, reader, wait=VERDICT_GRAPH_WAIT)
    stored = change.knowledge if isinstance(change.knowledge, dict) else {}
    return PullFacts(tuple(paths), impacted, unknown, stored if kind == tiers.KNOWLEDGE_KIND else None)


def _knowledge_others(knowledge: dict | None) -> dict | None:
    if knowledge is None:
        return None
    found = {}
    for key, value in knowledge.items():
        target = tiers.split_target(key)
        diff = knowledge_diff.KnowledgeDiff.from_json(value)
        if target is not None:
            found[target] = None if diff is None else list(diff.others)
    return found


async def retier(conn: AsyncConnection, change, facts: PullFacts, charter: dict, *, judged: bool | None = None) -> int:
    row = await store.locked_tier(conn, change.proposal_id)
    protected = [item for item in charter.get("protected_paths") or [] if isinstance(item, str)]
    try:
        found = tiers.tier_of(
            row.kind,
            named_paths(change.repo, list(facts.paths)),
            protected,
            list(facts.impacted),
            unknown=facts.unknown,
            knowledge=_knowledge_others(facts.knowledge) if row.kind == tiers.KNOWLEDGE_KIND else None,
            fix_of=row.fix_of,
            api=facts.api,
            evolvable=tiers.evolvable_paths(charter),
        )
    except ValueError:
        found = tiers.Tier(3, [f"kind {row.kind} is not a kind of change: tier 3"])
    if judged is None:
        judged = bool(getattr(change, "state", None) == "judged" and getattr(change, "passed", None) is True)
    replayed = partial(_replayed, conn, change, row.kind, paths=facts.paths, fix=row.fix_of, judged=judged)
    if found.tier <= row.tier:
        return await replayed(max(row.tier, change.tier), evolvable=found.evolvable)
    kept = list(row.tier_reasons or [])
    for reason in found.reasons[1:]:
        if reason not in kept:
            kept.append(reason)
    kept.append(f"the files the change really touches give it tier {found.tier}, not {row.tier}")
    await store.raise_proposal(conn, change.proposal_id, found.tier, kept)
    log.info(
        "curator change raised",
        extra={"change_id": change.id, "proposal_id": change.proposal_id, "tier": found.tier, "was": row.tier},
    )
    return await replayed(found.tier, evolvable=found.evolvable)


async def replay_verdict(conn: AsyncConnection, change_id: int, head_sha: str | None) -> dict:
    rows = await store.replay_rows(conn, change_id)
    return {**replay.verdict(rows, head_sha), "replays": len(rows)}


async def _replayed(
    conn: AsyncConnection,
    change,
    kind: str,
    tier: int,
    *,
    paths,
    fix: int | None = None,
    evolvable: bool = False,
    judged: bool = False,
) -> int:
    lowerable = tier != 3 or (evolvable and judged)
    if fix is not None or tier == 0 or not lowerable or kind not in tiers.REPLAY_KINDS:
        return tier
    harness = replay.harness_only(path for _, path in named_paths(change.repo, list(paths)))
    if harness is None:
        return tier
    found = await replay_verdict(conn, change.id, change.head_sha)
    won = found["reason"] if found["won"] else None
    found = tiers.Tier(tier, evolvable=evolvable)
    final = tiers.replay_tier(kind, found, harness=harness, won=won, judged=judged).tier
    if final != tier:
        log.info("curator change tier 0 by its replays", extra={"change_id": change.id, "was": tier})
    return final


async def _evolvable(conn: AsyncConnection, change, row) -> bool:
    if change.tier == 0:
        return True
    charter = await store.charter_body(conn, change.project_id)
    protected = [item for item in charter.get("protected_paths") or [] if isinstance(item, str)]
    paths = [(item.get("repo"), item.get("path")) for item in row.paths or [] if isinstance(item, dict)]
    named = [(repo, path) for repo, path in paths if isinstance(repo, str) and isinstance(path, str)]
    return tiers.tier_of(row.kind, named, protected, evolvable=tiers.evolvable_paths(charter)).evolvable


async def merge_tier(conn: AsyncConnection, change) -> tuple[int, str]:
    row = await store.merge_proposal(conn, change.proposal_id)
    why = f"tier {row.tier} waits for its owner to merge it"
    if row.fix_of is not None or row.tier == 0 or row.kind not in tiers.REPLAY_KINDS:
        return row.tier, why
    if row.tier == 3 and not (change.passed is True and await _evolvable(conn, change, row)):
        return row.tier, why
    found = await replay_verdict(conn, change.id, change.head_sha)
    if found["won"]:
        return 0, ""
    return row.tier, f"{why}; its replays did not win: {found['reason']}" if found["replays"] else why


def knowledge_sources(knowledge) -> list[str]:
    sources: list[str] = []
    for value in (knowledge or {}).values() if isinstance(knowledge, dict) else ():
        diff = knowledge_diff.KnowledgeDiff.from_json(value)
        sources += [source for source in diff.sources if source not in sources] if diff is not None else []
    return sources


def judge_checks(change) -> list[str]:
    if not isinstance(change.knowledge, dict) or not change.knowledge:
        return []
    return knowledge_diff.judge_checks(knowledge_sources(change.knowledge))


def judge_knowledge(change) -> dict | None:
    checks = judge_checks(change)
    if not checks:
        return None
    files = [key.partition(":")[2] for key in change.knowledge]
    return {"files": sorted(set(files)), "sources": knowledge_sources(change.knowledge), "checks": checks}
