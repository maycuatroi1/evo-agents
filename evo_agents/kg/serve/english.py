"""The English rendering ``query_english=append`` adds to a query that holds non-English letters."""

from __future__ import annotations

import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from evo_agents.kg.call_timing import phase
from evo_agents.kg.entities import core as entities
from evo_agents.kg.entities.mapping import EntitiesError

TIMEOUT_SECONDS = 3.0
CACHE_SIZE = 2048
MAX_QUERY_CHARS = 500
TASK = "translate-query"
PROMPT = (
    "Translate this search query about software into English. Keep identifiers, file names and English words as "
    'they are. Answer only a JSON object {{"english": "<the query in English>"}}.\n\nQuery: {query}'
)

_cache: OrderedDict[tuple[str, str], str] = OrderedDict()
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="query-english")


def is_foreign(query: str) -> bool:
    return any(ord(ch) > 127 and ch.isalpha() for ch in query)


def _ask(config: dict, query: str) -> str:
    answer = entities.call_task(config, TASK, PROMPT.format(query=query))
    english = answer.get("english")
    if not isinstance(english, str) or not english.strip():
        raise EntitiesError("the model gave no English query")
    return english.strip()


def english_of(config: dict | None, query: str) -> str | None:
    if not config or "model" not in config or not is_foreign(query) or len(query) > MAX_QUERY_CHARS:
        return None
    key = (str(config["model"]), query)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    with phase("translate"):
        future = _pool.submit(_ask, config, query)
        try:
            english = future.result(timeout=TIMEOUT_SECONDS)
        except (FutureTimeout, Exception):  # a failed or slow translation leaves the query as it is
            future.cancel()
            return None
    with _lock:
        _cache[key] = english
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return english


def appended(config: dict | None, query: str) -> str:
    english = english_of(config, query)
    return f"{query} {english}" if english else query
