"""The hub's side of the core plugin guard (docs/guard.md): the policy every worker and member gets, and the scrub
of the text the hub itself sends to a guarded repo."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents import private_names
from evo_agents.hub import cache
from evo_agents.hub.plugin.calls import enabled_query
from evo_agents.hub.tables import core as tables
from evo_agents.private_names import Policy

log = logging.getLogger(__name__)

PLUGIN = "guard"
MASK = "[private]"
NOT_IN = "[written in another language than"
POLICY_KEY = "guard:policy"
POLICY_TTL = 300.0

cache.watch(
    "guard",
    tables.guard_terms,
    tables.guard_targets,
    tables.plugins,
    tables.plugin_versions,
    tables.project_plugins,
    tables.agent_profiles,
)


def _projects():
    on = enabled_query().where(tables.plugins.c.name == PLUGIN).subquery()
    return select(on.c.project_id)


async def policy(conn: AsyncConnection) -> Policy:
    t, g = tables.guard_terms, tables.guard_targets
    terms = (await conn.execute(select(t.c.term).where(t.c.project_id.in_(_projects())))).scalars()
    targets = (await conn.execute(select(g.c.pattern, g.c.language).where(g.c.project_id.in_(_projects())))).all()
    entries = {e["h"]: e for term in terms for e in private_names.entries(term)}
    languages = {pattern: language for pattern, language in targets if language}
    handles: list[str] = []
    if targets:
        found = (await conn.execute(select(tables.agent_profiles.c.handle).distinct())).scalars()
        handles = sorted({private_names.handle_hash(handle) for handle in found})
    return Policy(
        terms=list(entries.values()),
        targets=[pattern for pattern, _ in targets],
        languages=languages,
        handles=handles,
    )


async def cached_policy(conn: AsyncConnection, store: cache.Cache | None) -> Policy:
    if store is None:
        return await policy(conn)

    async def load() -> dict:
        found = await policy(conn)
        return {"terms": found.terms, "targets": found.targets, "languages": found.languages, "handles": found.handles}

    kept = await store.fetch(cache.HUB, POLICY_KEY, POLICY_TTL, load)
    return Policy(
        terms=kept["terms"],
        targets=kept["targets"],
        languages=kept.get("languages") or {},
        handles=kept.get("handles") or [],
    )


def digest_of(found: Policy) -> str:
    return found.digest() if found.applies() else ""


def scrub(found: Policy | None, repo: str, *texts: str) -> list[str]:
    if found is None or not found.guards(repo):
        return list(texts)
    language = found.language(repo)
    matcher, out, taken = found.matcher(), [], 0
    for text in texts:
        if private_names.language_hits(text, language, limit=1):
            log.warning("text not in the language of a guarded repo replaced", extra={"repo": repo})
            out.append(f"{NOT_IN} {language}]")
            continue
        hits = matcher.find(text, limit=1000)
        if hits:
            text = private_names.normalized(text)
            for start, end in reversed(private_names.spans(hits)):
                text = text[:start] + MASK + text[end:]
            taken += len(hits)
        out.append(text)
    if taken:
        log.warning("private names taken out of text for a guarded repo", extra={"repo": repo, "names": taken})
    return out
