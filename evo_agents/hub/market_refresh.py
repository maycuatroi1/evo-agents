"""The hub's reading of plugin markets (docs/market.md): the index of each market source and the latest release of
each of its free isolated plugins, from GitHub. Nothing a refresh reads is trusted: an install checks it again."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents import __version__
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.bundle import MAX_BUNDLE, BundleError, read_bundle
from evo_agents.plugins.market import MAX_MARKET, MarketError, ReleaseError, read_market, release_assets
from evo_agents.plugins.signing import MAX_SIGNATURE

log = logging.getLogger(__name__)

API_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
MAX_ERROR_CHARS = 2000
MAX_RELEASE_BYTES = 1024 * 1024


class MarketUnavailable(Exception):
    pass


class Sealer(Protocol):
    def open_stored(self, stored: dict, aad: bytes) -> str: ...


def token_aad(source_id: int) -> bytes:
    return f"market-source:{source_id}".encode()


@dataclass(frozen=True)
class Answer:
    status: int
    headers: httpx.Headers
    body: bytes

    def json(self):
        return json.loads(self.body)


@dataclass(frozen=True)
class Index:
    data: bytes
    sha: str | None
    etag: str | None


class GitHubMarket:
    def __init__(self, config: HubConfig, token: str | None = None, transport: httpx.BaseTransport | None = None):
        self.api = config.github_api_url.rstrip("/")
        headers = {"User-Agent": f"evo-agents-hub/{__version__}", **API_HEADERS}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(timeout=httpx.Timeout(config.github_timeout), headers=headers, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubMarket:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _get(self, url: str, doing: str, *, limit: int, **kwargs) -> Answer | None:
        try:
            with self._http.stream("GET", url, **kwargs) as response:
                if response.status_code == 404:
                    return None
                if response.status_code == 304:
                    return Answer(304, response.headers, b"")
                if response.status_code >= 400:
                    raise MarketUnavailable(f"GitHub answered {response.status_code} while {doing}")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        raise MarketUnavailable(f"GitHub answered more than {limit} bytes while {doing}")
                return Answer(response.status_code, response.headers, bytes(body))
        except httpx.TimeoutException:
            raise MarketUnavailable(f"GitHub did not answer in time while {doing}") from None
        except httpx.HTTPError as exc:
            raise MarketUnavailable(f"GitHub could not be reached while {doing}: {type(exc).__name__}") from None

    def contents(self, repo: str, path: str, ref: str, etag: str | None = None) -> Index | None:
        doing = f"reading {path} of {repo} at {ref}"
        headers = {"If-None-Match": etag} if etag else {}
        url = f"{self.api}/repos/{repo}/contents/{path}"
        response = self._get(url, doing, limit=2 * MAX_MARKET, params={"ref": ref}, headers=headers)
        if response is None:
            raise MarketUnavailable(f"{repo} has no {path} at {ref}, or the hub may not read it")
        if response.status == 304:
            return None
        try:
            found = response.json()
            data = base64.b64decode(found["content"])
        except (ValueError, KeyError, TypeError):
            raise MarketUnavailable(f"GitHub did not give the contents of {path} while {doing}") from None
        return Index(data, found.get("sha"), response.headers.get("ETag"))

    def release(self, repo: str, tag: str | None) -> dict | None:
        where = f"tags/{tag}" if tag else "latest"
        response = self._get(
            f"{self.api}/repos/{repo}/releases/{where}", f"reading the releases of {repo}", limit=MAX_RELEASE_BYTES
        )
        if response is None:
            return None
        try:
            found = response.json()
        except ValueError:
            raise MarketUnavailable(f"GitHub did not describe a release of {repo}") from None
        return found if isinstance(found, dict) else None

    def download(self, asset: dict) -> bytes:
        name = str(asset.get("name"))
        limit = MAX_SIGNATURE if name.endswith(".json") else MAX_BUNDLE
        response = self._get(
            str(asset.get("url")),
            f"downloading {name}",
            limit=limit,
            headers={"Accept": "application/octet-stream"},
            follow_redirects=True,
        )
        if response is None:
            raise MarketUnavailable(f"GitHub has no asset {name}")
        return response.body


def _release_of(reader: GitHubMarket, item: dict, known: dict | None) -> dict:
    release = reader.release(item["repo"], None)
    if release is None:
        return {"error": f"{item['repo']} has no release"}
    try:
        assets = release_assets(item["id"], release)
    except ReleaseError as exc:
        return {"tag": release.get("tag_name"), "error": str(exc)}
    if known and known.get("tag") == assets.tag and "error" not in known:
        return known
    try:
        manifest = read_bundle(reader.download(assets.bundle)).manifest
    except BundleError as exc:
        return {"tag": assets.tag, "error": f"{assets.bundle.get('name')}: {exc}"}
    if manifest.id != item["id"] or manifest.version != assets.version:
        return {"tag": assets.tag, "error": f"the bundle of {assets.tag} is {manifest.id} {manifest.version}"}
    return {"tag": assets.tag, "version": manifest.version, "permissions": list(manifest.permissions)}


def read_source(reader: GitHubMarket, row) -> dict:
    index = reader.contents(row.repo, row.path, row.ref, row.etag if row.index is not None else None)
    values: dict = {"last_error": None}
    if index is None:
        market = row.index
    else:
        market = read_market(index.data)
        values.update(index=market, etag=index.etag, fetched_sha=index.sha)
    known = row.releases or {}
    releases = {}
    for item in market["plugins"]:
        if item["tier"] != "isolated" or item["price"]["kind"] != "free":
            continue
        try:
            releases[item["id"]] = _release_of(reader, item, known.get(item["id"]))
        except MarketUnavailable as exc:
            releases[item["id"]] = {**(known.get(item["id"]) or {}), "error": str(exc)}
    values["releases"] = releases
    return values


def _problem(exc: Exception) -> str:
    if isinstance(exc, MarketError):
        text = "the index is not plugin-market-v1: " + "; ".join(exc.problems)
    else:
        text = str(exc)
    return text[:MAX_ERROR_CHARS]


async def place_builtin(engine: AsyncEngine, config: HubConfig) -> None:
    sources = tables.market_sources
    repo = config.market_default_source
    async with engine.begin() as conn:
        held = (await conn.execute(select(sources).where(sources.c.builtin))).first()
        if repo is None:
            if held is not None:
                await conn.execute(delete(sources).where(sources.c.id == held.id))
            return
        if held is None:
            await conn.execute(pg_insert(sources).values(repo=repo, builtin=True).on_conflict_do_nothing())
        elif held.repo != repo:
            cleared = {"index": None, "etag": None, "fetched_sha": None, "releases": {}, "last_error": None}
            await conn.execute(update(sources).where(sources.c.id == held.id).values(repo=repo, **cleared))


def _token(row, sealer: Sealer | None) -> str | None:
    if row.token is None:
        return None
    if sealer is None:
        raise MarketUnavailable("the source's token is sealed and this hub has no EVO_HUB_SECRETS_KEY to open it")
    try:
        return sealer.open_stored(row.token, token_aad(row.id))
    except Exception:
        raise MarketUnavailable("the source's token does not open with this hub's key: set it again") from None


def _read(config: HubConfig, row, sealer: Sealer | None, transport) -> dict:
    try:
        with GitHubMarket(config, _token(row, sealer), transport) as reader:
            return read_source(reader, row)
    except (MarketUnavailable, MarketError) as exc:
        return {"last_error": _problem(exc)}


async def refresh(
    engine: AsyncEngine,
    config: HubConfig,
    sealer: Sealer | None,
    *,
    source_id: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    if source_id is None:
        await place_builtin(engine, config)
    sources = tables.market_sources
    query = select(sources).order_by(sources.c.id)
    if source_id is not None:
        query = query.where(sources.c.id == source_id)
    async with engine.begin() as conn:
        rows = (await conn.execute(query)).all()
    done = []
    for row in rows:
        values = await asyncio.to_thread(_read, config, row, sealer, transport)
        async with engine.begin() as conn:
            await conn.execute(update(sources).where(sources.c.id == row.id).values(fetched_at=func.now(), **values))
        done.append({"id": row.id, "repo": row.repo, "error": values.get("last_error")})
        log.info("market refreshed", extra={"source": row.repo, "failed": values.get("last_error") is not None})
    return done
