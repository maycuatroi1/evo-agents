"""The skill sync loop of a worker pool node's daemon."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path

from evo_agents.hub.api import paths, skills
from evo_agents.hub.client import Hub, HubError
from evo_agents.hub.runs import core as runs
from evo_agents.hub.skill_sync import Report, SkillSync

log = logging.getLogger(__name__)

POOL_LABEL = "pool="
SKILLS = paths.SKILLS
WORKER_SKILLS = skills.WORKER_SKILLS


def pool_of(labels: Sequence[str]) -> str | None:
    return next((label[len(POOL_LABEL) :] for label in labels if label.startswith(POOL_LABEL)), None)


class NodeHub(Hub):
    def __init__(self, url: str, token: str, timeout: float | None = None):
        options = {} if timeout is None else {"timeout": timeout}
        super().__init__(url, token, headers={runs.PROTOCOL_HEADER: runs.PROTOCOL_VERSION}, **options)

    def call(self, method: str, path: str, body: dict | None = None, *, timeout: float | None = None):
        if method == "GET" and path == paths.PROJECTS:
            return []
        if path == SKILLS or path.startswith((SKILLS + "?", SKILLS + "/global/")):
            path = WORKER_SKILLS + path[len(SKILLS) :]
        else:
            raise HubError(f"a pool node does not call {method} {path}")
        return super().call(method, path, body, timeout=timeout)


def sync_once(url: str, token: str, env: Mapping[str, str]) -> Report:
    home = Path(env["HOME"]) if env.get("HOME") else None
    return SkillSync(NodeHub(url, token), home=home, env=env).run()


async def sync_now(url: str, token: str, env: Mapping[str, str]) -> Report | None:
    try:
        report = await asyncio.to_thread(sync_once, url, token, env)
    except HubError as exc:
        level = logging.INFO if exc.status in (403, 404) else logging.WARNING
        log.log(level, "skills not synced", extra={"status": exc.status, "error": str(exc)})
        return None
    except Exception:  # a bug of the sync must not end the daemon's loop
        log.exception("the skill sync failed")
        return None
    extra = {"counts": report.counts(), "targets": len(report.targets)}
    if report.errors:
        log.warning("skills synced with errors", extra={**extra, "errors": report.errors})
    else:
        log.info("skills synced", extra=extra)
    return report


async def sync_loop(
    url: str,
    token: str,
    env: Mapping[str, str],
    stopping: asyncio.Event,
    *,
    every: float = runs.SKILL_SYNC_EVERY_SECONDS,
) -> None:
    while not stopping.is_set():
        await sync_now(url, token, env)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stopping.wait(), every)
