"""The hub's cache and its sliding-window rate limits (docs/hub.md, section Cache).

Shared by its processes on Redis when EVO_HUB_REDIS_URL names one, else kept in each process's memory."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
import weakref
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

REDIS_VARIABLE = "EVO_HUB_REDIS_URL"
SCHEMES = ("redis", "rediss", "unix")
CHANNEL = "hub_cache"
HUB = "~hub"
PREFIX = "evo:cache:"
TIMEOUT_SECONDS = 0.25
CONNECT_TIMEOUT_SECONDS = 0.5
BREAK_SECONDS = 5.0
DIRTY_SECONDS = 2.0
CHECK_EVERY_SECONDS = 15.0
MAX_LOCAL_KEYS = 10_000
MAX_WINDOW_KEYS = 10_000

MISSING = object()


class RedisUrlError(ValueError):
    pass


def redis_url(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    raw = (env.get(REDIS_VARIABLE) or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in SCHEMES or not (parts.hostname or (parts.scheme == "unix" and parts.path)):
        raise RedisUrlError(
            f"{REDIS_VARIABLE} must be a redis://, rediss:// or unix:// URL such as redis://redis:6379/0"
        )
    return raw


def area_of(key: str) -> str:
    return key.split(":", 1)[0]


_WATCHED: dict[str, dict[str, Rule]] = {}
_CASCADED: dict[str, set[str]] | None = None
_TOUCHED = "hub_cache_touched"
_caches: weakref.WeakSet[Cache] = weakref.WeakSet()


class Rule:
    __slots__ = ("columns", "inserts")

    def __init__(self, columns: frozenset[str] | None, inserts: bool):
        self.columns, self.inserts = columns, inserts

    def merged(self, other: Rule) -> Rule:
        if self.columns is None or other.columns is None:
            return Rule(None, self.inserts or other.inserts)
        return Rule(self.columns | other.columns, self.inserts or other.inserts)


def watch(area: str, *watched, inserts: bool = True) -> None:
    global _CASCADED
    from sqlalchemy import Table

    for item in watched:
        column = not isinstance(item, Table)
        table = item.table if column else item
        rule = Rule(frozenset({item.name}) if column else None, inserts)
        rules = _WATCHED.setdefault(table.name, {})
        rules[area] = rules[area].merged(rule) if area in rules else rule
    _CASCADED = None
    _listen()


def _cascaded() -> dict[str, set[str]]:
    global _CASCADED
    if _CASCADED is not None:
        return _CASCADED
    from evo_agents.hub.tables import core as tables

    reaches: dict[str, set[str]] = {}
    for table in tables.metadata.tables.values():
        for fk in table.foreign_keys:
            if (fk.ondelete or "").upper().split() in (["CASCADE"], ["SET", "NULL"]):
                reaches.setdefault(fk.column.table.name, set()).add(table.name)
    out: dict[str, set[str]] = {}
    for start in reaches:
        seen, todo = set(), [start]
        while todo:
            for child in reaches.get(todo.pop(), ()):
                if child not in seen:
                    seen.add(child)
                    todo.append(child)
        areas = set().union(*(_WATCHED.get(name, {}) for name in seen))
        if areas:
            out[start] = areas
    _CASCADED = out
    return out


def _listen() -> None:
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    if event.contains(Engine, "after_execute", _executed):
        return
    event.listen(Engine, "after_execute", _executed)
    event.listen(Engine, "commit", _committed)
    event.listen(Engine, "rollback", _rolled_back)


def _table_name(target) -> str | None:
    while target is not None and not hasattr(target, "foreign_keys"):
        target = getattr(target, "element", None)
    return getattr(target, "name", None)


def _written(statement, compiled) -> set[str]:
    from sqlalchemy.sql.dml import Delete, Insert, UpdateBase

    writes = [(statement, compiled)] if isinstance(statement, UpdateBase) else []
    for cte in getattr(compiled, "ctes", None) or ():
        if isinstance(getattr(cte, "element", None), UpdateBase):
            writes.append((cte.element, None))
    areas: set[str] = set()
    for write, compiled_as in writes:
        name = _table_name(write.table)
        if name is None:
            continue
        rules = _WATCHED.get(name, {})
        if isinstance(write, Delete):
            areas |= set(rules) | _cascaded().get(name, set())
        elif isinstance(write, Insert):
            upsert = getattr(write, "_post_values_clause", None) is not None
            areas |= {area for area, rule in rules.items() if rule.inserts or upsert}
        else:
            set_ = _set_columns(write, compiled_as)
            areas |= {area for area, rule in rules.items() if rule.columns is None or not set_ or rule.columns & set_}
    return areas


def _set_columns(update, compiled) -> set[str]:
    keys = list(getattr(update, "_values", None) or ())
    keys += list(getattr(compiled, "column_keys", None) or ()) if compiled is not None else []
    return {key if isinstance(key, str) else getattr(key, "name", None) or getattr(key, "key", "") for key in keys}


def _executed(conn, clauseelement, multiparams, params, execution_options, result) -> None:
    if not _WATCHED:
        return
    areas = _written(clauseelement, getattr(getattr(result, "context", None), "compiled", None))
    if not areas:
        return
    touched = conn.info.setdefault(_TOUCHED, set())
    from evo_agents.hub import wake

    for area in sorted(areas - touched):
        touched.add(area)
        wake.notify_sync(conn, CHANNEL, area)  # sent when the transaction commits, dropped with it on a rollback


def _committed(conn) -> None:
    for area in conn.info.pop(_TOUCHED, ()):
        for cache in list(_caches):
            cache.wrote(area)


def _rolled_back(conn) -> None:
    if conn.invalidated:  # its info went with the connection, and reading it would raise out of the rollback
        return
    conn.info.pop(_TOUCHED, None)


class Cache:
    def __init__(self, url: str | None = None, *, listener=None, clock: Callable[[], float] = time.monotonic):
        self.url, self.listener, self.clock = url, listener, clock
        self._values: OrderedDict[str, tuple[float, tuple, Any]] = OrderedDict()
        self._gens: dict[str, int] = {}
        self._dirty: dict[str, float] = {}
        self._clients: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self._down_until = 0.0
        self._missed = False
        self._checked: tuple[float, str] | None = None
        if listener is not None:
            listener.on(CHANNEL, self.heard)
        _caches.add(self)

    @property
    def shared(self) -> bool:
        return self.url is not None

    async def get(self, namespace: str, key: str, default=None):
        found, _ = await self._read(namespace, key)
        return default if found is MISSING else found

    async def set(self, namespace: str, key: str, value, ttl: float) -> None:
        _, tag = await self._read(namespace, key)
        await self._write(namespace, key, value, ttl, tag)

    async def fetch(self, namespace: str, key: str, ttl: float, load: Callable[[], Awaitable[Any]]):
        if not self._usable(area_of(key)):
            return await load()
        found, tag = await self._read(namespace, key)
        if found is not MISSING:
            return found
        value = await load()
        await self._write(namespace, key, value, ttl, tag)
        return value

    async def drop(self, namespace: str, prefix: str = "") -> None:
        bumped = f"area:{area_of(prefix)}" if prefix else f"ns:{namespace}"
        self._drop_local(namespace, prefix, bumped)
        if not self.shared:
            return
        client = self._client()
        if client is None:
            return
        try:
            await client.incr(PREFIX + "~gen:" + bumped)
            async for found in client.scan_iter(match=_glob(PREFIX + f"{namespace}:{prefix}") + "*", count=500):
                await client.unlink(found)
        except Exception as exc:
            self._failed(exc)

    def wrote(self, area: str) -> None:
        if self.shared:
            self._dirty[area] = self.clock() + DIRTY_SECONDS
        else:
            self._bump(f"area:{area}")

    def heard(self, payload: str | None) -> None:
        bumped = "~epoch" if payload is None else f"area:{payload}"
        self._bump(bumped)
        if not self.shared:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._bump_shared(bumped, payload), name="evo-hub-cache-drop")

    async def _bump_shared(self, bumped: str, area: str | None) -> None:
        client = self._client()
        if client is None:
            return
        try:
            await client.incr(PREFIX + "~gen:" + bumped)
        except Exception as exc:
            self._failed(exc)
            return
        if area is not None:
            self._dirty.pop(area, None)

    async def check(self) -> str:
        if not self.shared:
            return "off"
        now = self.clock()
        if self._checked is not None and now - self._checked[0] < CHECK_EVERY_SECONDS:
            return self._checked[1]
        client = self._client(ignore_break=True)
        try:
            if client is None:
                raise ConnectionError("no client")
            await asyncio.wait_for(client.ping(), TIMEOUT_SECONDS * 4)
            status = "ok"
        except Exception as exc:
            log.warning("health check: cache unavailable", extra={"error": type(exc).__name__})
            status = "error"
        self._checked = (now, status)
        return status

    async def close(self) -> None:
        try:
            client = self._clients.pop(asyncio.get_running_loop(), None)
        except RuntimeError:
            return
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass

    def _usable(self, area: str) -> bool:
        if self.listener is not None:
            if not self.listener.up:
                self.listener.start()  # its first (re)connection bumps the epoch; until then nothing is kept
                return False
        until = self._dirty.get(area)
        if until is not None:
            if self.clock() < until:
                return False
            del self._dirty[area]
        return not self.shared or self.clock() >= self._down_until

    async def _read(self, namespace: str, key: str) -> tuple[Any, tuple | None]:
        names = ("~epoch", f"ns:{namespace}", f"area:{area_of(key)}")
        if not self.shared:
            tag = tuple(self._gens.get(name, 0) for name in names)
            kept = self._values.get(f"{namespace}:{key}")
            if kept is None or kept[0] <= self.clock() or kept[1] != tag:
                return MISSING, tag
            return kept[2], tag
        client = self._client()
        if client is None:
            return MISSING, None
        try:
            raw, *gens = await client.mget([PREFIX + f"{namespace}:{key}", *(PREFIX + "~gen:" + n for n in names)])
        except Exception as exc:
            self._failed(exc)
            return MISSING, None
        await self._recovered(client)
        tag = tuple(int(gen or 0) for gen in gens)
        if raw is None:
            return MISSING, tag
        kept = json.loads(raw)
        return (kept["v"], tag) if tuple(kept["t"]) == tag else (MISSING, tag)

    async def _write(self, namespace: str, key: str, value, ttl: float, tag: tuple | None) -> None:
        if tag is None:
            return
        if not self.shared:
            self._values[f"{namespace}:{key}"] = (self.clock() + ttl, tag, value)
            self._values.move_to_end(f"{namespace}:{key}")
            while len(self._values) > MAX_LOCAL_KEYS:
                self._values.popitem(last=False)
            return
        client = self._client()
        if client is None:
            return
        body = json.dumps({"t": tag, "v": value}, separators=(",", ":"))
        try:
            await client.set(PREFIX + f"{namespace}:{key}", body, px=max(1, int(ttl * 1000)))
        except Exception as exc:
            self._failed(exc)

    def _bump(self, name: str) -> None:
        self._gens[name] = self._gens.get(name, 0) + 1

    def _drop_local(self, namespace: str, prefix: str, bumped: str) -> None:
        self._bump(bumped)
        for kept in [k for k in self._values if k.startswith(f"{namespace}:{prefix}")]:
            del self._values[kept]

    def _client(self, *, ignore_break: bool = False):
        if self.url is None or (not ignore_break and self.clock() < self._down_until):
            return None
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None:
            import redis.asyncio

            client = redis.asyncio.Redis.from_url(
                self.url,
                socket_timeout=TIMEOUT_SECONDS,
                socket_connect_timeout=CONNECT_TIMEOUT_SECONDS,
                retry_on_timeout=False,
            )
            self._clients[loop] = client
        return client

    def _failed(self, exc: BaseException) -> None:
        if self.clock() >= self._down_until:
            log.warning(
                "cache unavailable: the hub reads Postgres instead",
                extra={"error": type(exc).__name__, "retry_s": BREAK_SECONDS},
            )
        self._down_until = self.clock() + BREAK_SECONDS
        self._missed = True

    async def _recovered(self, client) -> None:
        if not self._missed:
            return
        try:
            await client.incr(PREFIX + "~gen:~epoch")
            self._missed = False
        except Exception as exc:
            self._failed(exc)


def _glob(text: str) -> str:
    return "".join("\\" + c if c in "*?[]\\" else c for c in text)


class LocalWindow:
    def __init__(
        self, limit: int, window: float, max_keys: int = MAX_WINDOW_KEYS, clock: Callable[[], float] = time.monotonic
    ):
        self.limit, self.window, self.max_keys, self.clock = limit, window, max_keys, clock
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float] | None:
        times = self._hits.get(key)
        while times and times[0] <= now - self.window:
            times.popleft()
        if times is not None and not times:
            del self._hits[key]
            return None
        return times

    def retry_after(self, key: str) -> int | None:
        now = self.clock()
        times = self._recent(key, now)
        if times is None or len(times) < self.limit:
            return None
        return max(1, math.ceil(times[0] + self.window - now))

    def hit(self, key: str) -> None:
        now = self.clock()
        times = self._recent(key, now) or deque(maxlen=self.limit)
        self._hits.pop(key, None)
        times.append(now)
        self._hits[key] = times
        while len(self._hits) > self.max_keys:
            del self._hits[next(iter(self._hits))]


# KEYS[1] the window's sorted set; ARGV: limit, window in ms, 1 to count a hit, a member unique to the hit.
_WINDOW_SCRIPT = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local limit, window = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
if ARGV[3] == '1' then
  redis.call('ZADD', KEYS[1], now, ARGV[4])
  redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -(limit + 1))
  redis.call('PEXPIRE', KEYS[1], window)
end
if redis.call('ZCARD', KEYS[1]) < limit then return 0 end
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
return math.max(1, tonumber(oldest[2]) + window - now)
"""


class Window:
    def __init__(self, cache: Cache, name: str, local: LocalWindow):
        self.cache, self.name, self.local = cache, name, local
        self._serial = 0

    @property
    def limit(self) -> int:
        return self.local.limit

    @property
    def window(self) -> float:
        return self.local.window

    async def retry_after(self, key: str) -> int | None:
        return await self._run(key, hit=False)

    async def hit(self, key: str) -> None:
        await self._run(key, hit=True)

    async def _run(self, key: str, *, hit: bool) -> int | None:
        client = self.cache._client() if self.cache.shared else None
        if client is not None:
            self._serial += 1
            member = f"{os.getpid()}:{id(self)}:{self._serial}:{time.time_ns()}"
            args = (self.limit, int(self.window * 1000), "1" if hit else "0", member)
            try:
                wait_ms = int(await client.eval(_WINDOW_SCRIPT, 1, f"{PREFIX}~rate:{self.name}:{key}", *args))
            except Exception as exc:
                self.cache._failed(exc)
            else:
                return math.ceil(wait_ms / 1000) if wait_ms > 0 else None
        if hit:
            self.local.hit(key)
            return None
        return self.local.retry_after(key)
