"""The rankers core plugins contribute to the hub's searches (extension point ``rankers``, version 1)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.access import ProjectRules
from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.redact import redact
from evo_agents.kg.rank.explore import ends_marked
from evo_agents.kg.serve.search import braced, stemmed, unbraced, unstemmed

log = logging.getLogger(__name__)

POINT = "rankers"
BUDGET = 2.0
MAX_HITS = 50
MAX_HIT_CHARS = 600
REST_AFTER_NO_ORDERS = 3
REST_SECONDS = 30.0


@dataclass(frozen=True)
class RankHit:
    id: str
    text: str
    source: str


@dataclass(frozen=True)
class Ranker:
    plugin: str
    name: str
    sink: str
    handler: Callable
    project: str
    project_id: int


async def project_rankers(
    conn: AsyncConnection, project: str, project_id: int, rules: ProjectRules, enabled: list | None = None
) -> list[Ranker]:
    found: list[Ranker] = []
    if enabled is None:
        enabled = await plugin_calls.enabled_plugins(conn, project_id)
    for row in enabled:
        if row.tier != "core":
            continue
        manifest = row.manifest
        declared = [item["id"] for item in manifest.get("egress") or ()]
        for item in (manifest.get("contributes") or {}).get(POINT) or []:
            sink = item.get("sink") or (declared[0] if len(declared) == 1 else None)
            if sink not in declared or sink not in rules.policy.sinks or sink in getattr(rules, "_closed", set()):
                continue
            try:
                handler = plugin_calls.load(item["python"])
            except Exception:
                log.exception("ranker does not load", extra={"plugin": row.name, "ranker": item.get("name")})
                continue
            found.append(Ranker(row.name, item["name"], sink, handler, project, project_id))
    return found


class Rests:
    def __init__(self, after: int = REST_AFTER_NO_ORDERS, seconds: float = REST_SECONDS):
        self.after, self.seconds = after, seconds
        self._streak: dict[tuple, int] = {}
        self._until: dict[tuple, float] = {}

    @staticmethod
    def key(ranker: Ranker) -> tuple:
        return ranker.plugin, ranker.name, ranker.project_id

    def resting(self, ranker: Ranker) -> bool:
        return time.monotonic() < self._until.get(self.key(ranker), 0.0)

    def answered(self, ranker: Ranker, ordered: bool) -> None:
        key = self.key(ranker)
        if ordered:
            self._streak.pop(key, None)
            self._until.pop(key, None)
            return
        self._streak[key] = streak = self._streak.get(key, 0) + 1
        if streak >= self.after:
            self._until[key] = time.monotonic() + self.seconds


def rests_of(state: Any) -> Rests:
    found = getattr(state, "ranker_rests", None)
    if found is None:
        found = Rests()
        try:
            state.ranker_rests = found
        except AttributeError:
            pass
    return found


def clears(rules: ProjectRules, label: Any, sink: str) -> bool:
    stored = rules.stored(label) if label is not None else rules.top()
    return stored is not None and rules.policy.allows(stored, sink)


def cut(text: str) -> str:
    text = redact(re.sub(r"\s+", " ", str(text))).strip()
    return text if len(text) <= MAX_HIT_CHARS else text[: MAX_HIT_CHARS - 1] + "…"


async def _answer(ranker: Ranker, params: dict, state: Any) -> Any:
    context = CoreContext(
        ranker.plugin, state.engine, state.config, ranker.project, ranker.project_id, sink=ranker.sink
    )
    if inspect.iscoroutinefunction(ranker.handler):
        return await ranker.handler(params, context)
    result = await asyncio.to_thread(ranker.handler, params, context)
    return await result if inspect.isawaitable(result) else result


def _order(answer: Any, ids: Sequence[str]) -> list[str] | None:
    named = answer.get("order") if isinstance(answer, dict) else None
    if not isinstance(named, list) or not all(isinstance(each, str) for each in named):
        return None
    if len(set(named)) != len(named) or not set(named) <= set(ids):
        return None
    left = [each for each in ids if each not in set(named)]
    return [*named, *left]


async def rerank(
    state: Any,
    rankers: Sequence[Ranker],
    query: str,
    source: str,
    hits: Sequence[RankHit],
    cleared: Mapping[str, Sequence[bool]],
) -> list[str] | None:
    ids = [hit.id for hit in hits]
    if len(hits) < 2 or not rankers or len(set(ids)) != len(ids):
        return None
    by_id = dict(zip(ids, hits, strict=True))
    current = list(ids)
    changed = False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BUDGET
    rests = rests_of(state)
    for ranker in rankers:
        left = deadline - loop.time()
        if left <= 0:
            break
        ok = cleared.get(ranker.sink) or ()
        may = {each for each, yes in zip(ids, ok, strict=False) if yes}
        slots = [i for i, each in enumerate(current) if each in may][:MAX_HITS]
        sent = [current[i] for i in slots]
        if len(sent) < 2 or rests.resting(ranker):
            continue
        params = {
            "project": ranker.project,
            "project_id": ranker.project_id,
            "query": query,
            "source": source,
            "sink": ranker.sink,
            "hits": [{"id": each, "text": by_id[each].text, "source": by_id[each].source} for each in sent],
        }
        try:
            answer = await asyncio.wait_for(_answer(ranker, params, state), timeout=left)
        except TimeoutError:
            rests.answered(ranker, False)
            log.warning("ranker too late", extra={"plugin": ranker.plugin, "ranker": ranker.name})
            break
        except Exception:
            rests.answered(ranker, False)
            log.exception("ranker failed", extra={"plugin": ranker.plugin, "ranker": ranker.name})
            continue
        order = _order(answer, sent)
        rests.answered(ranker, order is not None)
        if order is None:
            log.warning("ranker answered no order", extra={"plugin": ranker.plugin, "ranker": ranker.name})
            continue
        for slot, each in zip(slots, order, strict=True):
            current[slot] = each
        changed = True
    return current if changed else None


def _kg_text(node: dict, matched: Any) -> str:
    snippet = matched.get("snippet") if isinstance(matched, dict) else None
    return cut(" ".join(str(part) for part in (node.get("kind"), node.get("name"), snippet) if part))


def _grouped(text: str) -> bool:
    return any(line.startswith("  [") for line in text.split("\n"))


def _reordered_text(text: str, count: int, order: Sequence[int]) -> str | None:
    if _grouped(text):
        return None
    lines = unbraced(unstemmed(text.split("\n")))
    starts = [i for i, line in enumerate(lines) if not line.startswith("    >")]
    if len(starts) < count + 1 or count < 1:
        return None
    first = starts[len(starts) - count]
    if first < 1:
        return None
    blocks = [
        lines[a:b]
        for a, b in zip([*starts[len(starts) - count :]], [*starts[len(starts) - count + 1 :], len(lines)], strict=True)
    ]
    return "\n".join([*lines[:first], *stemmed(braced([line for index in order for line in blocks[index]]))])


async def rerank_kg(state: Any, access: Any, query: str, result: dict, found: list[Ranker] | None = None) -> dict:
    data = result.get("structuredContent")
    items = data.get("results") if isinstance(data, dict) else None
    if result.get("isError") or not isinstance(items, list) or data.get("truncated"):
        return result
    if found is None:
        async with state.engine.begin() as conn:
            found = await project_rankers(conn, access.name, access.project_id, access.rules)
    if not found:
        return result
    data = {**data, "reranked": False}
    result = {**result, "structuredContent": data}
    if len(items) < 2:
        return result
    text = result["content"][0].get("text") if result.get("content") else None
    if not isinstance(text, str) or _grouped(text) or ends_marked(text):
        return result
    matched = data.get("matched") if isinstance(data.get("matched"), dict) else {}
    hits = [RankHit(str(node.get("id")), _kg_text(node, matched.get(node.get("id"))), "kg") for node in items]
    cleared = {
        sink: [clears(access.rules, node.get("label"), sink) for node in items] for sink in {r.sink for r in found}
    }
    order = await rerank(state, found, query, "kg", hits, cleared)
    if order is None:
        return result
    where = {hit.id: index for index, hit in enumerate(hits)}
    indexes = [where[each] for each in order]
    moved = _reordered_text(text, len(items), indexes)
    if moved is None:
        return result
    content = [{**result["content"][0], "text": moved}, *result["content"][1:]]
    return {
        **result,
        "content": content,
        "structuredContent": {**data, "results": [items[index] for index in indexes], "reranked": True},
    }
