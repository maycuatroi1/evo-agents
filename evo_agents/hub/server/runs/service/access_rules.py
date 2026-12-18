"""What the token of a run that runs as its owner never reaches, what its owner may let it reach, and the audit row of
each write made with it (docs/credentials.md)."""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import RUN_REACH_GROUPS
from evo_agents.hub.server import audit
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

_UNDER = r"(?:/.*)?"
_PROJECT = r"/v1/projects/[^/]+"
_RUN = rf"{_PROJECT}/runs/[^/]+"
REACH_GROUPS = RUN_REACH_GROUPS
AGENTS, WORKERS, CURATOR, RELEASES, ANSWERS, RUNS = REACH_GROUPS
RUN_REACH_PATH = "/v1/autonomy/run-reach"
REFUSED = (
    (
        "secrets",
        "secrets and everything that holds a credential's value",
        (
            "/v1/secrets",
            "/v1/admin/credentials",
            "/v1/secret-transfers",
            "/v1/shares",
            "/v1/accounts",
            "/v1/shared-accounts",
            "/v1/account-policies",
            "/v1/agent-accounts",
            "/v1/provider-accounts",
            rf"{_PROJECT}/agents/[^/]+/(?:accounts|provider-accounts)",
            rf"{_PROJECT}/browser-identities",
            rf"{_PROJECT}/access-check",
            rf"{_RUN}/(?:credentials|accounts)",
        ),
    ),
    (
        "tokens",
        "tokens, invite links and signing in",
        (
            "/v1/tokens",
            "/v1/admin/tokens",
            "/v1/admin/invites",
            "/v1/invites",
            r"/v1/auth/(?!whoami$)[^/]+",
            rf"{_PROJECT}/signal-ingest-keys",
        ),
    ),
    (
        "terminal",
        "the worker protocol and the terminal, live view, takeover and handback of a run",
        ("/v1/worker", rf"{_RUN}/(?:terminal|browser|takeover|handback)"),
    ),
    (
        "run access",
        "granting a run its owner's account, its own included, or widening what the owner's runs reach",
        (rf"{_RUN}/access", RUN_REACH_PATH),
    ),
    (WORKERS, "workers, their pools and join tokens", ("/v1/workers", "/v1/worker-pools", "/v1/org/workers")),
)
WRITES_REFUSED = (
    (
        "grants",
        "a grant or a user's admin, which outlive the run",
        ("/v1/admin/projects/[^/]+/grants", "/v1/admin/users"),
    ),
    (
        "autonomy",
        "the owner's autonomy: preferences, stops, policies and the org chart",
        ("/v1/autonomy", r"/v1/org(?!/workers(?:/|$))", rf"{_PROJECT}/policy"),
    ),
    (AGENTS, "a project's agent profiles and agent types", (rf"{_PROJECT}/agents", rf"{_PROJECT}/agent-types")),
    (
        RUNS,
        "starting a run or sending one a message, which carries the owner's account into work of its own",
        (
            rf"{_PROJECT}/runs$",
            rf"{_PROJECT}/plan-runs",
            rf"{_PROJECT}/author-runs",
            rf"{_PROJECT}/cron-jobs",
            rf"{_RUN}/(?:rerun|messages)",
            rf"{_PROJECT}/local-runs/[^/]+/inbox",
            r"/v1/x/editorial/[^/]+/posts/[^/]+/run",
        ),
    ),
    (
        "decisions",
        "answering a decision of any run or approving work, which is the owner's own judgment",
        (
            rf"{_PROJECT}/decisions/[^/]+/answer",
            rf"{_PROJECT}/local-runs/[^/]+/decisions/[^/]+/answered",
            rf"{_RUN}/approve",
            rf"{_PROJECT}/merge-queue",
            rf"{_PROJECT}/loop/resume",
            rf"{_PROJECT}/goals/[^/]+/baseline/",
            r"/v1/x/builder/[^/]+/proposals",
        ),
    ),
    (
        CURATOR,
        "the Curator's charter, proposals, changes, probes and builds, which judge and change the agents' own work",
        (rf"{_PROJECT}/curator",),
    ),
    (
        RELEASES,
        "a project's release schedule and checking it now, which may queue the cut of a release",
        (rf"{_PROJECT}/releases/(?:run|schedule|resume)",),
    ),
    (
        ANSWERS,
        "asking an answer job of a project's graph, whose batches the hub hands agents as review runs",
        (r"/v1/kg/[^/]+/answers$",),
    ),
)
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
NEW_RUN = (
    "a run's token (evr_...) acts as its owner but starts no run and hands no agent work, so the owner's account "
    "never passes on into work of its own: the owner does that with their own sign-in"
)
ACTING_RUN: ContextVar[int | None] = ContextVar("acting_run", default=None)
ACTING_REACH: ContextVar[frozenset[str]] = ContextVar("acting_reach", default=frozenset())
MAX_PATH_CHARS = 500


def _pattern(path: str) -> str:
    return path[:-1] if path.endswith("$") else path + _UNDER


def _compiled(groups) -> tuple[tuple[str, str, re.Pattern], ...]:
    return tuple(
        (group, why, re.compile("(?:" + "|".join(_pattern(path) for path in patterns) + ")"))
        for group, why, patterns in groups
    )


_REFUSED = _compiled(REFUSED)
_WRITES_REFUSED = _compiled(WRITES_REFUSED)
_REACH = frozenset(REACH_GROUPS)


def reach_order(groups) -> tuple[str, ...]:
    given = set(groups)
    return tuple(group for group in REACH_GROUPS if group in given)


def refusal(method: str, path: str, reach: frozenset[str] = frozenset()) -> str | None:
    opened = reach & _REACH
    groups = _REFUSED + (_WRITES_REFUSED if method.upper() in WRITE_METHODS else ())
    for group, why, pattern in groups:
        if group in opened or not pattern.fullmatch(path):
            continue
        refused = f"a run's token (evr_...) acts as its owner but never reaches {why} (group {group}): the owner does "
        if group not in REACH_GROUPS:
            return refused + "that with their own sign-in"
        allowed = ",".join(reach_order(reach | {group}))
        return (
            f"{refused}that with their own sign-in, or lets their runs reach it with `evo-agents hub autonomy "
            f"run-reach --allow {allowed}`"
        )
    return None


@contextmanager
def acting(run_id: int, reach: frozenset[str]):
    run = ACTING_RUN.set(run_id)
    opened = ACTING_REACH.set(reach)
    try:
        yield
    finally:
        ACTING_REACH.reset(opened)
        ACTING_RUN.reset(run)


def new_run_refusal() -> str | None:
    if ACTING_RUN.get() is None:
        return None
    reach = ACTING_REACH.get()
    if RUNS in reach:
        return None
    allowed = ",".join(reach_order(reach | {RUNS}))
    return f"{NEW_RUN}, or lets their runs start runs with `evo-agents hub autonomy run-reach --allow {allowed}`"


@contextmanager
def release_dispatch():
    acting = ACTING_RUN.set(None)
    try:
        yield
    finally:
        ACTING_RUN.reset(acting)


def refuse_new_run() -> None:
    why = new_run_refusal()
    if why is not None:
        log.warning("a run's token was refused a new run", extra={"run_id": ACTING_RUN.get()})
        raise HTTPException(403, why)


async def record_write(engine: AsyncEngine, principal, method: str, path: str, status: int) -> None:
    from evo_agents.hub.server.runs.service.audits import run_target

    r, p = tables.runs, tables.projects
    shown = path if len(path) <= MAX_PATH_CHARS else path[:MAX_PATH_CHARS] + "..."
    try:
        async with engine.begin() as conn:
            row = (
                await conn.execute(
                    select(r.c.project_id, p.c.name, r.c.plan_id, r.c.step_key)
                    .join_from(r, p, p.c.id == r.c.project_id)
                    .where(r.c.id == principal.run_id)
                )
            ).one()
            run = run_target(row.name, row.plan_id, row.step_key, principal.run_id)
            target = f"{run} {method} {shown} {status}"
            await audit.record(
                conn,
                actor_id=principal.user_id,
                token_id=principal.token_id,
                action=audit.RUN_ACCESS_WRITE,
                target=target,
                project_id=row.project_id,
            )
    except Exception as exc:  # the answer went out already; the row is the only thing lost
        log.warning(
            "a write made with a run's token was not audited",
            extra={"run_id": principal.run_id, "method": method, "status": status, "error": type(exc).__name__},
        )
