"""The English rendering ``query_english=append`` adds to a query that holds non-English letters."""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from evo_agents.kg.call_timing import phase
from evo_agents.kg.entities import core as entities
from evo_agents.kg.entities.mapping import EntitiesError
from evo_agents.schema.policy import Label

TIMEOUT_SECONDS = 3.0
CACHE_SIZE = 2048
MAX_QUERY_CHARS = 500
MAX_PENDING = 4
TARGET_KEYS = ("url", "command", "model", "sink", "reasoning")
TASK = "translate-query"
PROMPT = (
    "Translate this search query about software into English. Keep identifiers, file names and English words as "
    'they are. Answer only a JSON object {{"english": "<the query in English>"}}.\n\nQuery: {query}'
)

_cache: OrderedDict[tuple[str, str, str], str] = OrderedDict()
_lock = threading.Lock()
_pending = threading.BoundedSemaphore(MAX_PENDING)
_pool = ThreadPoolExecutor(max_workers=MAX_PENDING, thread_name_prefix="query-english")


def is_foreign(query: str) -> bool:
    return any(ord(ch) > 127 and ch.isalpha() for ch in query)


def sink_cleared(policy, project: str, clearance: tuple[int, int] | None, config: dict) -> bool:
    sink = config.get("sink")
    if policy is None or clearance is None or not isinstance(sink, str):
        return False
    if entities.sink_problem(policy, sink) is not None:
        return False
    # A query may hold anything the session's own sink is cleared to see.
    return policy.allows(Label(clearance[0], clearance[1], "U", frozenset({project})), sink)


def target_of(config: dict) -> str:
    target = {k: config.get(k) for k in TARGET_KEYS}
    return hashlib.sha256(json.dumps(target, sort_keys=True, default=str).encode()).hexdigest()


def bound(config: dict | None, keys: dict | None) -> bool:
    name = config.get("key_env") if config else None
    if not config or "url" not in config or "command" in config or not isinstance(name, str):
        return False
    return bool((keys or {}).get(name))


def cached(config: dict, query: str, project: str) -> str | None:
    with _lock:
        return _cache.get((project, target_of(config), query))


def _ask(config: dict, query: str, keys: dict | None) -> str:
    try:
        answer = entities.call_task(config, TASK, PROMPT.format(query=query), keys)
    finally:
        _pending.release()
    english = answer.get("english")
    if not isinstance(english, str) or not english.strip():
        raise EntitiesError("the model gave no English query")
    return english.strip()


def wanted(config: dict | None, query: str, *, project: str, policy, clearance: tuple[int, int] | None) -> bool:
    if not config or "model" not in config or not is_foreign(query) or len(query) > MAX_QUERY_CHARS:
        return False
    return sink_cleared(policy, project, clearance, config)


def english_of(
    config: dict | None,
    query: str,
    *,
    project: str,
    policy,
    clearance: tuple[int, int] | None,
    keys: dict | None = None,
    managed: bool = False,
) -> str | None:
    if not wanted(config, query, project=project, policy=policy, clearance=clearance):
        return None
    assert config is not None
    if managed and not bound(config, keys):
        return None
    key = (project, target_of(config), query)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    if not _pending.acquire(blocking=False):
        return None
    with phase("translate"):
        try:
            future = _pool.submit(_ask, config, query, keys)
        except RuntimeError:
            _pending.release()
            return None
        try:
            english = future.result(timeout=TIMEOUT_SECONDS)
        except (FutureTimeout, Exception):  # a failed or slow translation leaves the query as it is
            return None
    with _lock:
        _cache[key] = english
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return english


def renderings(config: dict | None, queries, **guard) -> dict[str, str]:
    found = {}
    for query in dict.fromkeys(queries):
        english = english_of(config, query, managed=True, **guard)
        if english:
            found[query] = english
    return found


def appended(config: dict | None, query: str, **guard) -> str:
    english = english_of(config, query, **guard)
    return with_english(query, english)


def with_english(query: str, english: str | None) -> str:
    return f"{query} {english}" if english else query
