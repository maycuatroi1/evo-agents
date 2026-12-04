"""What a use case waits for between its deliver done and ``delivered`` (plan delivered-means-verified, criteria a2,
a5 and a6), and the first-pass rate of the project's deliveries.

``srs_ledger.sync`` asks it for each ``delivering`` row whose deliver is done:

- ``release_branch``: each repo the plan run changed reached its release branch (``repos.<repo>.release_branch``, else
  its target branch, else its default branch), as ``release_reads`` read it on the forge and wrote in the deliver's
  ``detail["release"]``; a repo not read yet, or whose merge is not in the branch, waits with its branch and its PR.
- ``acceptance``: each criterion of the use case in its document's approved version (else the latest) has a result
  passed or waived (``srs.service.acceptance``); with ``loop.delivery.qa`` person, a passed result a run's agent
  recorded counts only once a member records one too. The criteria unchecked, or passed by an agent alone, are named.
- ``failed``: a criterion whose newest result failed.

A use case without criteria is delivered as before, flagged ``no_acceptance``. ``returned`` finds the use cases the
Loop delivered that a criterion failed after; ``first_pass_rate`` is the share of the Loop's deliveries of the last
WINDOW_DAYS days that no criterion sent back, which ``measure`` writes as the signal FIRST_PASS_RATE of the project.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import signals
from evo_agents.hub.autonomy.core import QA_PERSON, RELEASE_BRANCH, TARGET_BRANCH
from evo_agents.hub.runs.core import work_repos
from evo_agents.hub.srs.acceptance import criteria
from evo_agents.hub.srs.backlog import DELIVER as FROM_DELIVER
from evo_agents.hub.srs.backlog import DELIVERED, DELIVERING, UNDELIVERED, ref_key
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

RELEASE, ACCEPTANCE, FAILED = "release_branch", "acceptance", "failed"  # what a use case waits on
PASSED, CLEARED = "passed", "cleared"  # outcomes of srs_acceptance_results, with FAILED and waived
USE_CASE = "use_case"
FIRST_PASS_RATE = "delivery.first_pass_rate"
WINDOW_DAYS = 90
RATE_UNIT = "percent"
RATE_SOURCE = "evo-agents loop"
RATE_TEXT = (
    "the share of the use cases the Loop delivered in the last 90 days that no acceptance criterion sent back to the "
    "backlog"
)


async def releases(conn: AsyncConnection, project_id: int, delivers: Iterable) -> dict[int, dict[str, str]]:
    """Each deliver of ``delivers`` (rows with ``id`` and ``run_id``) -> the repos its newest plan run changed whose
    release branch is not their target branch, with that branch. A repo whose release branch is its target branch
    reached it once its deliver is done, as the deliver is done once its repos merged there, so it is left out."""
    from evo_agents.hub.server.autonomy.service.policies import effective_policy  # it imports the Loop's state
    from evo_agents.hub.server.loop.view import run_chains

    delivers = [row for row in delivers if row.run_id is not None]
    if not delivers:
        return {}
    chains = await run_chains(conn, [row.run_id for row in delivers])
    newest = {row.id: chains[row.run_id][-1] for row in delivers}
    r = tables.runs
    query = select(r.c.id, r.c.repos).where(r.c.id.in_(sorted(set(newest.values()))))
    repos = {row.id: work_repos(row.repos) for row in await conn.execute(query)}
    policy = (await effective_policy(conn, project_id))["repos"]
    found: dict[int, dict[str, str]] = {}
    for deliver, run in newest.items():
        found[deliver] = {}
        for entry in repos.get(run, []):
            name = entry.get("repo")
            own = policy.get(name) if isinstance(name, str) else None
            release = own.get(RELEASE_BRANCH) if isinstance(own, dict) else None
            if release and release != own.get(TARGET_BRANCH):
                found[deliver][name] = release
    return found


@dataclass
class Criteria:
    """The criteria of a use case as the gate reads them: how many, and the ids of each kind not passed yet."""

    total: int = 0
    unchecked: list[str] = field(default_factory=list)
    unsigned: list[str] = field(default_factory=list)  # passed by a run's agent alone, with qa person
    failed: list[str] = field(default_factory=list)
    failed_at: dict[str, object] = field(default_factory=dict)  # criterion id -> when its failed result was recorded


async def _version(conn: AsyncConnection, document_id: int) -> int | None:
    """The id of the document's approved version, else of its latest; None without any."""
    d, v = tables.srs.documents, tables.srs.versions
    approved = await conn.scalar(select(d.c.approved_version).where(d.c.id == document_id))
    query = select(v.c.id).where(v.c.document_id == document_id)
    query = query.where(v.c.number == approved) if approved is not None else query.order_by(v.c.number.desc())
    return await conn.scalar(query.limit(1))


async def criteria_of(
    conn: AsyncConnection, project_id: int, document_id: int, codes: Iterable[str], qa: str
) -> dict[str, Criteria]:
    """The criteria of use cases ``codes`` of document ``document_id`` by ``ref_key``, in its approved version (else
    its latest), each with the newest result of its words, as ``srs.service.acceptance`` judges them: a cleared one
    is unchecked. A use case the version lacks is left out. The tables of srs are read here, as the feature srs is not
    imported by the Loop's callers (docs/structure.md)."""
    version_id = await _version(conn, document_id)
    if version_id is None:
        return {}
    iv, i, r = tables.srs.item_versions, tables.srs.items, tables.srs.acceptance_results
    query = (
        select(i.c.id, i.c.key, i.c.code, iv.c.fields)
        .join_from(iv, i, i.c.id == iv.c.item_id)
        .where(iv.c.version_id == version_id, i.c.project_id == project_id, i.c.kind == USE_CASE)
    )
    wanted = {ref_key(code) for code in codes}
    cases = [row for row in await conn.execute(query) if ref_key(row.code or row.key) in wanted]
    if not cases:
        return {}
    query = select(r.c.item_id, r.c.digest, r.c.outcome, r.c.run_id, r.c.created_at).where(
        r.c.item_id.in_([row.id for row in cases])
    )
    newest: dict[tuple[int, str], object] = {}
    for result in await conn.execute(query.order_by(r.c.id)):
        newest[(result.item_id, result.digest)] = result
    found: dict[str, Criteria] = {}
    for case in cases:
        seen = found.setdefault(ref_key(case.code or case.key), Criteria())
        for criterion in criteria(case.fields):
            seen.total += 1
            result = newest.get((case.id, criterion.digest))
            if result is None or result.outcome == CLEARED:
                seen.unchecked.append(criterion.id)
            elif result.outcome == FAILED:
                seen.failed.append(criterion.id)
                seen.failed_at[criterion.id] = result.created_at
            elif result.outcome == PASSED and qa == QA_PERSON and result.run_id is not None:
                seen.unsigned.append(criterion.id)
    return found


def waiting_on(release: Mapping | None, repos: Iterable[str], criteria: Criteria | None) -> list[dict]:
    """What a use case whose deliver is done waits for: each repo of ``repos`` (the plan run changed) whose merge
    ``release`` (the deliver's ``detail["release"]``) does not have in its release branch, then the criteria failed,
    then those not passed yet; empty when it is delivered."""
    waits = []
    release = release or {}
    for repo in sorted(repos):
        read = release.get(repo)
        if not isinstance(read, dict) or read.get("in") is not True:
            read = read if isinstance(read, dict) else {}
            waits.append({"on": RELEASE, "repo": repo, "branch": read.get("branch"), "pr": read.get("pr")})
    if criteria is not None and criteria.failed:
        waits.append({"on": FAILED, "criteria": list(criteria.failed)})
    if criteria is not None and (criteria.unchecked or criteria.unsigned):
        wait = {"on": ACCEPTANCE, "criteria": [*criteria.unchecked, *criteria.unsigned]}
        if criteria.unsigned:
            wait["person"] = list(criteria.unsigned)  # passed by an agent, waiting for a member's verdict
        waits.append(wait)
    return waits


async def delivering(conn: AsyncConnection, project_id: int) -> list[dict]:
    """The use cases of the project the Loop holds in ``delivering``, by document and code, with what each waits on."""
    s, d = tables.srs_delivery, tables.srs.documents
    query = (
        select(d.c.slug, s.c.code, s.c.item_id, s.c.evidence)
        .join_from(s, d, d.c.id == s.c.document_id)
        .where(s.c.project_id == project_id, s.c.state == DELIVERING, s.c.source == FROM_DELIVER)
        .order_by(d.c.slug, s.c.code_key)
    )
    found = []
    for row in await conn.execute(query):
        waits = row.evidence.get("waiting_on") if isinstance(row.evidence, dict) else None
        waits = [wait for wait in waits if isinstance(wait, dict)] if isinstance(waits, list) else []
        found.append({"document": row.slug, "code": row.code, "item": row.item_id, "waiting_on": waits})
    return found


async def delivered_any(conn: AsyncConnection, project_id: int) -> bool:
    """Whether the Loop delivered any use case of the project, which a failed criterion may send back."""
    s = tables.srs_delivery
    query = select(s.c.code).where(s.c.project_id == project_id, s.c.state == DELIVERED, s.c.source == FROM_DELIVER)
    return (await conn.execute(query.limit(1))).first() is not None


async def returned(conn: AsyncConnection, project_id: int, qa: str) -> list:
    """The rows the Loop delivered (source deliver) whose use case has a criterion failed since: (row, criteria)."""
    s = tables.srs_delivery
    query = select(s.c.document_id, s.c.code, s.c.goal_id, s.c.item_id, s.c.evidence, s.c.updated_at).where(
        s.c.project_id == project_id, s.c.state == DELIVERED, s.c.source == FROM_DELIVER
    )
    rows = list(await conn.execute(query))
    if not rows:
        return []
    r = tables.srs.acceptance_results
    documents = sorted({row.document_id for row in rows})
    failing = select(r.c.document_id, func.max(r.c.created_at).label("at")).where(
        r.c.document_id.in_(documents), r.c.outcome == FAILED
    )
    failing = failing.group_by(r.c.document_id)
    newest = {row.document_id: row.at for row in await conn.execute(failing)}
    by_document: dict[int, list] = {}
    for row in rows:
        if row.document_id in newest and newest[row.document_id] > row.updated_at:
            by_document.setdefault(row.document_id, []).append(row)
    found = []
    for document_id, held in by_document.items():
        read = await criteria_of(conn, project_id, document_id, [row.code for row in held], qa)
        for row in held:
            seen = read.get(ref_key(row.code))
            if seen is not None and any(at > row.updated_at for at in seen.failed_at.values()):
                found.append((row, seen))
    return found


async def first_pass_rate(conn: AsyncConnection, project_id: int) -> float | None:
    """The percent of the Loop's deliveries of the last WINDOW_DAYS days that went through on the first pass: the use
    cases it delivered flagged ``first_pass``, over those it delivered and those it returned; None without any."""
    s = tables.srs_delivery
    since = func.now() - timedelta(days=WINDOW_DAYS)
    query = select(s.c.state, s.c.evidence).where(
        s.c.project_id == project_id,
        s.c.source == FROM_DELIVER,
        s.c.state.in_((DELIVERED, UNDELIVERED)),
        s.c.updated_at >= since,
    )
    passed = counted = 0
    for row in await conn.execute(query):
        evidence = row.evidence if isinstance(row.evidence, dict) else {}
        if row.state == DELIVERED and "first_pass" in evidence:
            counted += 1
            passed += int(evidence["first_pass"] is True)
        elif row.state == UNDELIVERED and "returned" in evidence:
            counted += 1
    return None if not counted else round(100 * passed / counted, 1)


async def measure(conn: AsyncConnection, project_id: int) -> bool:
    """Write the project's FIRST_PASS_RATE now, as its first admin, registering the key the first time; whether a
    signal went in. A project without an admin, a hub sink or a delivery to count takes none."""
    value = await first_pass_rate(conn, project_id)
    g, k = tables.grants, tables.signal_keys
    admin = await conn.scalar(
        select(g.c.user_id).where(g.c.project_id == project_id, g.c.role == "admin").order_by(g.c.user_id).limit(1)
    )
    if value is None or admin is None:
        return False
    key = {"name": FIRST_PASS_RATE, "unit": RATE_UNIT, "description": RATE_TEXT, "source": RATE_SOURCE}
    await conn.execute(
        insert(k).values(project_id=project_id, kind="number", created_by=admin, **key).on_conflict_do_nothing()
    )
    rules = await signals.project_rules(conn, project_id)
    pusher = signals.Pusher(project_id, rules, "member", user_id=admin)
    item = SimpleNamespace(
        key=FIRST_PASS_RATE,
        value=value,
        text=None,
        source=None,
        measured_at=None,
        tenant=None,
        synthetic=False,
        external_id=None,
        level=None,
    )
    try:
        async with conn.begin_nested():
            done = await signals.push(conn, pusher, [item], WINDOW_DAYS)
    except signals.SignalError as exc:
        log.info("the first-pass rate of the deliveries was not written", extra={"why": exc.message})
        return False
    if done.rejected:
        log.info("the first-pass rate of the deliveries was not written", extra={"why": done.rejected[0]["reason"]})
    return done.accepted > 0


__all__ = [
    "ACCEPTANCE",
    "FAILED",
    "FIRST_PASS_RATE",
    "RELEASE",
    "WINDOW_DAYS",
    "Criteria",
    "criteria_of",
    "delivered_any",
    "delivering",
    "first_pass_rate",
    "measure",
    "releases",
    "returned",
    "waiting_on",
]
