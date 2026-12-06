"""Routes of the hub several modules ask, each written once."""

from __future__ import annotations

from typing import Any

from evo_agents.hub.api.routes import route

PROJECTS = route("projects")
WHOAMI = route("auth/whoami")
AUTH_CONFIG = route("auth/config")
AUTH_GITHUB = route("auth/github")
AUTH_LOGOUT = route("auth/logout")
BLOB_UPLOADS = route("blobs/uploads")
BLOB_COMMIT = route("blobs/commit")
BLOBS = route("blobs")
WORKERS = route("workers")
MACHINES = route("machines")
WORKER_POOLS = route("worker-pools")
SKILLS = route("skills")
NOTIFICATIONS = route("me/notifications")
MEMORIES = route("memories")
CLI_PLUGINS = route("cli/plugins")
GUARD_POLICY = route("guard/policy")
SELLER_API = route("seller-api")


def project(name: str) -> str:
    return route("projects", name)


def machine(key: Any) -> str:
    return route("machines", key)


def worker(worker_id: Any, *parts: Any) -> str:
    return route("workers", worker_id, *parts)
