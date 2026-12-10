"""The sources of a project's graph that core plugins keep in the hub's database: extension point ``kg_sources``
(docs/plugins.md, Extension points)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.kg.sources import decisions as kg_decisions
from evo_agents.hub.kg.sources import opportunities as kg_opportunities
from evo_agents.hub.kg.sources import problems as kg_problems
from evo_agents.hub.plugin.calls import CoreContext, effective_grant, enabled_plugins, load
from evo_agents.hub.plugin.events import PERMISSION
from evo_agents.kg.project import Project
from evo_agents.kg.protocol import TIME_PATTERN, finalize_item, validate_message
from evo_agents.kg.replace import FIRST_TIME, drop_sources, keep_cursor, replace_source
from evo_agents.schema.policy import DEFAULT_LEVELS, DEFAULT_LOCATIONS

log = logging.getLogger(__name__)

POINT = "kg_sources"
SOURCE_PREFIX = "plugin."
CONNECTOR = "plugin"
UPLOAD_PREFIX = "upload."
UPLOAD_CONNECTOR = "upload"
SOURCE_TIMEOUT_SECONDS = 300.0
ITEM_KEYS = frozenset({"id", "kind", "rev_time", "uri", "parent", "title", "body", "fragments", "props", "label"})
IDENTIFIER_KIND = re.compile(r"^[A-Z][A-Za-z0-9]*$")
MAX_IDENTIFIERS = 50
MAX_PATTERN_CHARS = 500
MAX_ALIASES = 1000
CURSOR_KEYS = frozenset({"item", "at"})
MAX_PROBLEMS = 50
MAX_PROBLEM_CHARS = 500
HUB = "hub"
READS_CHATS = PERMISSION["chat.message"]


class SourceFailure(Exception):
    pass


@dataclass(frozen=True)
class PluginSource:
    id: str
    plugin: str
    items: tuple[dict, ...]
    identifiers: tuple[dict, ...]
    left_out: int = 0
    cursor: dict | None = None
    problems: tuple[str, ...] = ()


def source_id(plugin: str) -> str:
    return f"{SOURCE_PREFIX}{plugin}"


def _ladder(knowledge: dict) -> tuple[list[str], list[str]]:
    policy = knowledge.get("policy") or {}
    return list(policy.get("levels") or DEFAULT_LEVELS), list(policy.get("locations") or DEFAULT_LOCATIONS)


def kg_label(label, project: str, levels: list[str], locations: list[str]) -> dict | None:
    if not isinstance(label, dict):
        return None
    projects = label.get("projects", [project])
    if not isinstance(projects, list) or set(projects) != {project}:
        return None
    level = label.get("level") if label.get("level") in levels else levels[-1]
    found = {"level": level, "integrity": "T" if label.get("integrity") == "T" else "U"}
    if label.get("location") is not None:
        found["location"] = label["location"] if label["location"] in locations else locations[-1]
    if label.get("audience") not in (None, []):
        found["audience"] = label["audience"]
    return found


def _item(source: str, raw, ladder: tuple[str, ...], project: str) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"].startswith(f"{source}:"):
        raise SourceFailure(f"source {source} answered an item that is not one of its own")
    if not ITEM_KEYS.issuperset(raw):
        raise SourceFailure(f"source {source} answered an item with keys kg/1 does not allow")
    label = kg_label(raw.get("label"), project, *ladder)
    if label is None:
        return None
    item = finalize_item({**raw, "label": label, "rev_time": raw.get("rev_time") or FIRST_TIME, "rev": "-"})
    item["rev"] = item["hash"]
    if validate_message(item):
        raise SourceFailure(f"source {source} answered an item kg/1 does not allow")
    return item


def _identifiers(source: str, raw) -> tuple[dict, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_IDENTIFIERS:
        raise SourceFailure(f"source {source} answered identifiers that are not a list of at most {MAX_IDENTIFIERS}")
    found: list[dict] = []
    for entry in raw:
        kind = entry.get("kind") if isinstance(entry, dict) else None
        pattern = entry.get("pattern") if isinstance(entry, dict) else None
        if not isinstance(kind, str) or not IDENTIFIER_KIND.match(kind):
            raise SourceFailure(f"source {source} answered an identifier without a kind")
        if not isinstance(pattern, str) or not 0 < len(pattern) <= MAX_PATTERN_CHARS:
            raise SourceFailure(f"source {source} answered an identifier without a pattern")
        try:
            empty = re.fullmatch(pattern, "") is not None
        except re.error:
            raise SourceFailure(f"source {source} answered a pattern that does not compile") from None
        if empty:
            raise SourceFailure(f"source {source} answered a pattern that matches nothing at all")
        aliases = entry.get("aliases")
        if aliases is not None and (
            not isinstance(aliases, dict)
            or len(aliases) > MAX_ALIASES
            or not all(isinstance(a, str) and isinstance(c, str) and a and c for a, c in aliases.items())
        ):
            raise SourceFailure(
                f"source {source} answered aliases that are not {{alias: code}} of at most {MAX_ALIASES}"
            )
        wanted = {"kind": kind, "pattern": pattern, **({"aliases": dict(aliases)} if aliases else {})}
        if wanted not in found:
            found.append(wanted)
    return tuple(found)


def _cursor(source: str, raw) -> dict | None:
    if raw is None:
        return None
    item = raw.get("item") if isinstance(raw, dict) else None
    if not isinstance(item, str) or set(raw) != CURSOR_KEYS or not item.startswith(f"{source}:"):
        raise SourceFailure(f"source {source} answered a cursor that is not {{item, at}} of an item of its own")
    if not isinstance(raw["at"], str) or not re.match(TIME_PATTERN, raw["at"]):
        raise SourceFailure(f"source {source} answered a cursor without a time")
    return {"item": raw["item"], "at": raw["at"]}


def _problems(source: str, raw) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(problem, str) and problem for problem in raw):
        raise SourceFailure(f"source {source} answered problems that are not a list of lines")
    return tuple(problem[:MAX_PROBLEM_CHARS] for problem in raw[:MAX_PROBLEMS])


def checked(source: str, plugin: str, answer, knowledge: dict, project: str) -> PluginSource:
    if not isinstance(answer, dict) or not isinstance(answer.get("items"), list):
        raise SourceFailure(f"source {source} did not answer {{items, identifiers}}")
    ladder = tuple(_ladder(knowledge))
    items, ids, left_out = [], set(), 0
    for raw in answer["items"]:
        item = _item(source, raw, ladder, project)
        if item is None:
            left_out += 1
        elif item["id"] in ids:
            raise SourceFailure(f"source {source} answered two items with one id")
        else:
            ids.add(item["id"])
            items.append(item)
    identifiers = _identifiers(source, answer.get("identifiers"))
    cursor, problems = _cursor(source, answer.get("cursor")), _problems(source, answer.get("problems"))
    return PluginSource(source, plugin, tuple(items), identifiers, left_out, cursor, problems)


async def _read(engine: AsyncEngine, config, row, item: dict, project_id: int, project: str, knowledge: dict):
    source = source_id(row.name)
    context = CoreContext(row.name, engine, config, project, project_id)
    try:
        answer = load(item["python"])({"source": source, "project": project}, context)
        if inspect.isawaitable(answer):
            answer = await asyncio.wait_for(answer, SOURCE_TIMEOUT_SECONDS)
    except Exception as exc:  # a core plugin's own code may raise anything; it fails the build, never the worker
        log.exception("kg source failed", extra={"plugin": row.name, "project": project})
        raise SourceFailure(f"the kg source of plugin {row.name} failed ({type(exc).__name__})") from None
    found = checked(source, row.name, answer, knowledge, project)
    if found.left_out:
        log.warning("kg source items left out", extra={"plugin": row.name, "project": project, "items": found.left_out})
    return found


class HubSource(ABC):
    source: ClassVar[str]

    @abstractmethod
    async def read(self, conn: AsyncConnection, project_id: int, project: str, base_url: str | None) -> dict: ...

    async def sources(
        self, conn: AsyncConnection, project_id: int, project: str, base_url: str | None, knowledge: dict
    ) -> list[PluginSource]:
        answer = await self.read(conn, project_id, project, base_url)
        if not answer["items"]:
            return []
        return [checked(self.source, HUB, answer, knowledge, project)]


class ProblemsSource(HubSource):
    source = kg_problems.SOURCE

    async def read(self, conn: AsyncConnection, project_id: int, project: str, base_url: str | None) -> dict:
        return await kg_problems.read(conn, project_id, project, base_url)


class OpportunitiesSource(HubSource):
    source = kg_opportunities.SOURCE

    async def read(self, conn: AsyncConnection, project_id: int, project: str, base_url: str | None) -> dict:
        return await kg_opportunities.read(conn, project_id, project, base_url)


class DecisionsSource(HubSource):
    source = kg_decisions.SOURCE

    async def read(self, conn: AsyncConnection, project_id: int, project: str, base_url: str | None) -> dict:
        return await kg_decisions.read(conn, project_id)


HUB_SOURCES: tuple[HubSource, ...] = (ProblemsSource(), OpportunitiesSource(), DecisionsSource())


async def read_sources(
    conn: AsyncConnection, engine: AsyncEngine, config, project_id: int, project: str, knowledge: dict
) -> list:
    found = []
    for row in await enabled_plugins(conn, project_id):
        contributed = (row.manifest.get("contributes") or {}).get(POINT) or []
        if row.tier == "core" and contributed and contributed[0].get("python"):
            found.append(await _read(engine, config, row, contributed[0], project_id, project, knowledge))
    base_url = getattr(config, "public_url", None)
    base_url = base_url if isinstance(base_url, str) else None
    for source in HUB_SOURCES:
        found += await source.sources(conn, project_id, project, base_url, knowledge)
    return found


async def reads_chats(conn: AsyncConnection, project_id: int) -> bool:
    for row in await enabled_plugins(conn, project_id):
        contributed = (row.manifest.get("contributes") or {}).get(POINT)
        if row.tier == "core" and contributed and READS_CHATS in effective_grant(row):
            return True
    return False


def knowledge_with(knowledge: dict, sources: list[PluginSource]) -> dict:
    if not sources:
        return knowledge
    levels, locations = _ladder(knowledge)
    floor = {"level": levels[0], "location": locations[0], "integrity": "T"}
    ids = {source.id for source in sources}
    kept = [
        entry for entry in knowledge.get("sources") or [] if not (isinstance(entry, dict) and entry.get("id") in ids)
    ]
    added = [
        {"id": source.id, "connector": _connector(source.id), "label": floor} for source in sorted(sources, key=_by_id)
    ]
    identifiers: list[dict] = []
    for entry in [i for source in sorted(sources, key=_by_id) for i in source.identifiers]:
        if entry not in identifiers:
            identifiers.append(dict(entry))
    for entry in knowledge.get("identifiers") or []:
        if (entry.get("kind"), entry.get("pattern")) not in {(i["kind"], i["pattern"]) for i in identifiers}:
            identifiers.append(entry)
    found = {**knowledge, "sources": kept + added}
    if identifiers:
        found["identifiers"] = identifiers
    return found


def _by_id(source: PluginSource) -> str:
    return source.id


def _connector(source: str) -> str:
    return UPLOAD_CONNECTOR if source.startswith(UPLOAD_PREFIX) else CONNECTOR


def keep_sources(project: Project, sources: list[PluginSource]) -> None:
    corpus = project.corpus()
    try:
        for source in sources:
            connector = _connector(source.id)
            replace_source(corpus, source.id, list(source.items), connector=connector, project=project.name)
            keep_cursor(corpus, source.id, source.cursor)
        keep = {source.id for source in sources}
        for prefix in (SOURCE_PREFIX, UPLOAD_PREFIX):
            drop_sources(corpus, prefix, keep, connector=_connector(prefix), project=project.name)
    finally:
        corpus.close()


__all__ = [
    "CONNECTOR",
    "HUB_SOURCES",
    "POINT",
    "SOURCE_PREFIX",
    "UPLOAD_CONNECTOR",
    "UPLOAD_PREFIX",
    "HubSource",
    "PluginSource",
    "SourceFailure",
    "checked",
    "keep_sources",
    "kg_label",
    "knowledge_with",
    "read_sources",
    "reads_chats",
    "source_id",
]
