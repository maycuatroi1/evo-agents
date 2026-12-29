"""The MCP Skills extension (io.modelcontextprotocol/skills) on /mcp: the hub's skills, for OAuth sessions alone."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import time
from collections import OrderedDict
from urllib.parse import quote

import psycopg
from fastapi import FastAPI, HTTPException
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    BlobResourceContents,
    ReadResourceRequestParams,
    ReadResourceResult,
    RequestParams,
    TextResourceContents,
)
from sqlalchemy import exc as sa_exc
from starlette.requests import Request

from evo_agents.hub.server.mcp.gate import http_detail
from evo_agents.hub.server.paging import WHOLE
from evo_agents.hub.server.security import OAUTH, Principal
from evo_agents.hub.server.skill_bundles.models.skills import Skill
from evo_agents.hub.server.skill_bundles.service import skills as skill_service
from evo_agents.hub.skills import SKILL_FILE, Contents, skill_frontmatter

log = logging.getLogger(__name__)

EXTENSION = "io.modelcontextprotocol/skills"
SCHEME = "skill://"
TTL_MS = 300_000
CACHE_SCOPE = "private"
PARALLEL_FETCHES = 8
KEPT_MANIFESTS = 512
UNKNOWN = "no skill you can read on this hub has this URI"


class GetSkillParams(RequestParams):
    uri: str


def served(user: Principal | None) -> bool:
    return user is not None and user.kind == OAUTH and user.scope is None


def root(skill: Skill) -> str:
    where = "global" if skill.project is None else f"project/{skill.project}"
    return f"{SCHEME}{where}/{skill.name}/"


def _manifest(contents: Contents) -> tuple[dict, tuple[tuple[str, str, int], ...]]:
    top = next(entry for entry in contents.files if entry.path == SKILL_FILE)
    frontmatter = json.loads(json.dumps(skill_frontmatter(top.data.decode("utf-8")), default=str))
    listed = tuple(
        (quote(entry.path), "sha256:" + hashlib.sha256(entry.data).hexdigest(), len(entry.data))
        for entry in contents.files
    )
    return frontmatter, listed


def _content(uri: str, path: str, data: bytes) -> TextResourceContents | BlobResourceContents:
    mime = "text/markdown" if path.endswith(".md") else mimetypes.guess_type(path)[0]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        blob = base64.b64encode(data).decode("ascii")
        return BlobResourceContents(uri=uri, mime_type=mime or "application/octet-stream", blob=blob)
    return TextResourceContents(uri=uri, mime_type=mime or "text/plain", text=text)


def _user(ctx) -> Principal | None:
    request = getattr(ctx, "request", None)
    state = request.scope.get("state", {}) if isinstance(request, Request) else {}
    return state.get("principal")


class SkillsExtension:
    def __init__(self, hub: FastAPI, low):
        self.hub = hub
        self._manifests: OrderedDict[str, tuple[dict, tuple[tuple[str, str, int], ...]]] = OrderedDict()
        self._resources_read = low.get_request_handler("resources/read").handler
        low.add_request_handler("skills/list", RequestParams, self._list)
        low.add_request_handler("skills/get", GetSkillParams, self._get)
        low.add_request_handler("resources/read", ReadResourceRequestParams, self._read)

    async def _list(self, ctx, params) -> dict:
        async def answer(user: Principal) -> dict:
            found = await self._visible(user)
            limit = asyncio.Semaphore(PARALLEL_FETCHES)

            async def entry(skill: Skill) -> dict | None:
                async with limit:
                    try:
                        return await self._entry(skill)
                    except skill_service.UnreadableBundle:
                        return None

            entries = await asyncio.gather(*(entry(skill) for skill in found))
            listed = [entry for entry in entries if entry is not None]
            return {"resultType": "complete", "skills": listed, "ttlMs": TTL_MS, "cacheScope": CACHE_SCOPE}

        return await self._answered(ctx, "skills/list", answer)

    async def _get(self, ctx, params: GetSkillParams) -> dict:
        async def answer(user: Principal) -> dict:
            skill = await self._find(user, params.uri)
            if params.uri != root(skill) + SKILL_FILE:
                raise MCPError(INVALID_PARAMS, UNKNOWN)
            entry = await self._entry(skill)
            return {"resultType": "complete", "skill": entry, "ttlMs": TTL_MS, "cacheScope": CACHE_SCOPE}

        return await self._answered(ctx, "skills/get", answer)

    async def _read(self, ctx, params: ReadResourceRequestParams):
        if not params.uri.startswith(SCHEME) or not served(_user(ctx)):
            return await self._resources_read(ctx, params)

        async def answer(user: Principal) -> ReadResourceResult:
            skill = await self._find(user, params.uri)
            contents = await skill_service.files(self.hub.state.blobs, self.hub.state.config, skill)
            self._keep(skill.sha256, _manifest(contents))
            base = root(skill)
            for entry in contents.files:
                uri = base + quote(entry.path)
                if uri == params.uri:
                    found = _content(uri, entry.path, entry.data)
                    return ReadResourceResult(contents=[found], ttl_ms=TTL_MS, cache_scope=CACHE_SCOPE)
            raise MCPError(INVALID_PARAMS, UNKNOWN)

        return await self._answered(ctx, "resources/read", answer)

    async def _answered(self, ctx, method: str, answer):
        started = time.perf_counter()
        user = _user(ctx)
        if not served(user):
            raise MCPError(METHOD_NOT_FOUND, "Method not found", method)
        failed = True
        try:
            result = await answer(user)
            failed = False
            return result
        except MCPError:
            raise
        except HTTPException as exc:
            raise MCPError(INTERNAL_ERROR, http_detail(exc)) from None
        except (psycopg.OperationalError, sa_exc.OperationalError) as exc:
            log.warning("mcp skills: database unavailable", extra={"method": method, "error": type(exc).__name__})
            raise MCPError(INTERNAL_ERROR, "the hub database is unavailable; try again shortly") from None
        except Exception:
            log.exception("mcp skills failed", extra={"method": method})
            raise MCPError(INTERNAL_ERROR, "the hub failed to answer") from None
        finally:
            log.info(
                "mcp skills",
                extra={
                    "method": method,
                    "login": user.login,  # pyright: ignore[reportOptionalMemberAccess]
                    "error": failed,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

    async def _visible(self, user: Principal) -> list[Skill]:
        state = self.hub.state
        return await skill_service.list_skills(state.engine, state.config, user, None, None, WHOLE)

    async def _find(self, user: Principal, uri: str) -> Skill:
        if uri.startswith(SCHEME):
            for skill in await self._visible(user):
                if uri.startswith(root(skill)):
                    return skill
        raise MCPError(INVALID_PARAMS, UNKNOWN)

    async def _entry(self, skill: Skill) -> dict:
        kept = self._manifests.get(skill.sha256)
        if kept is None:
            kept = _manifest(await skill_service.files(self.hub.state.blobs, self.hub.state.config, skill))
        self._keep(skill.sha256, kept)
        frontmatter, listed = kept
        base = root(skill)
        return {
            "uri": base + SKILL_FILE,
            "frontmatter": frontmatter,
            "resources": [{"uri": base + path, "digest": digest, "size": size} for path, digest, size in listed],
        }

    def _keep(self, sha256: str, manifest) -> None:
        self._manifests[sha256] = manifest
        self._manifests.move_to_end(sha256)
        while len(self._manifests) > KEPT_MANIFESTS:
            self._manifests.popitem(last=False)
