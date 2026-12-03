"""What the Loop writes in the ledger of delivery (``delivery``) for the use cases of a build it makes or a deliver it
adopts (plan srs-backlog-loop, criteria a3 and a6): ``delivering`` while a work item is on them, ``delivered`` when its
deliver is done, ``undelivered`` again when it is cancelled. The rows are of source ``deliver``, with ``item_id`` the
work item that holds them; a use case an admin or the knowledge graph put in another state is not touched, as only a
row that is ``delivering`` is read here.

- ``hold`` puts the use cases of a work item in ``delivering``, in the transaction that made the work item.
- ``sync`` reads each such row's work item: a ``build`` through its newest ``deliver`` (else, for a build done with a
  plan that a deliver of the Loop had already, as ``covering`` lets one be, the newest deliver of that plan), a
  ``deliver`` itself. A deliver
  done makes the use case ``delivered`` with the plan and the merge requests of the queue as its evidence
  (``plan``, ``merges``, ``after_sha``, ``build``, ``deliver``); one cancelled, or a build cancelled before it had a
  deliver, puts it back in the backlog. A tick calls it after it reconciled the work items, so a deliver that moved this
  tick is read in it.

A deliver done is not enough on its own (plan delivered-means-verified, ``verification``): the use case stays
``delivering`` while a repo its plan run changed has not reached its release branch or a criterion of it is not passed
(or waived), its row's evidence saying what it waits on (``waiting_on``), and goes to ``delivered`` once nothing is
left, flagged ``no_acceptance`` when it has no criteria and ``first_pass`` when no criterion failed on the way. A use
case the Loop delivered that a criterion fails after goes back to ``undelivered`` (``returned``, ``returns`` counted
across its rows); each tick that delivers or returns one writes the project's ``delivery.first_pass_rate``. A row
delivered before the gate keeps its state until a criterion of it fails.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.autonomy.core import QA_AGENT
from evo_agents.hub.server.loop import delivery, verification
from evo_agents.hub.server.loop.model import BUILD, CANCELLED, DELIVER, DONE
from evo_agents.hub.srs.backlog import DELIVER as FROM_DELIVER
from evo_agents.hub.srs.backlog import DELIVERED, DELIVERING, UNDELIVERED, ref_key
from evo_agents.hub.tables import core as tables


async def hold(
    conn: AsyncConnection,
    project_id: int,
    document_id: int,
    codes: Iterable[str],
    item_id: int,
    goal_id: int | None,
    evidence: Mapping | None = None,
) -> int:
    """Put use cases ``codes`` of document ``document_id`` in ``delivering``, held by work item ``item_id``; how many
    rows changed."""
    codes = list(codes)
    s = tables.srs_delivery
    query = select(s.c.code_key, s.c.evidence).where(
        s.c.document_id == document_id, s.c.code_key.in_([ref_key(code) for code in codes])
    )
    returns = {
        row.code_key: row.evidence["returns"]
        for row in await conn.execute(query)
        if isinstance(row.evidence, dict) and isinstance(row.evidence.get("returns"), int)
    }
    changed = 0
    for code in codes:
        row = {"item": item_id, **(evidence or {})}
        if ref_key(code) in returns:
            row["returns"] = returns[ref_key(code)]  # how many times a failed criterion sent it back
        done = await delivery.record(
            conn, project_id, document_id, code, DELIVERING, FROM_DELIVER, row, goal_id=goal_id, item_id=item_id
        )
        changed += int(done)
    return changed


async def _merges(conn: AsyncConnection, project_id: int, plan_id: str | None) -> tuple[list[int], list[str]]:
    """The ids of the merge requests of the queue for ``plan_id``, and the commits they merged."""
    if not plan_id:
        return [], []
    q = tables.merge_queue
    query = select(q.c.id, q.c.after_sha).where(q.c.project_id == project_id, q.c.plan_id == plan_id).order_by(q.c.id)
    rows = (await conn.execute(query)).all()
    return [row.id for row in rows], [row.after_sha for row in rows if row.after_sha]


async def held(conn: AsyncConnection, project_id: int) -> list[tuple]:
    """The ``delivering`` rows of the project's ledger held by a work item, each with the item and the deliver it
    waits on (None for a build whose deliver is not made yet): (row, item, deliver)."""
    s, i = tables.srs_delivery, tables.loop_items
    rows = (
        await conn.execute(
            select(s.c.document_id, s.c.code, s.c.goal_id, s.c.item_id, s.c.evidence).where(
                s.c.project_id == project_id, s.c.state == DELIVERING, s.c.item_id.is_not(None)
            )
        )
    ).all()
    if not rows:
        return []
    columns = (i.c.id, i.c.kind, i.c.state, i.c.reason, i.c.plan_id, i.c.parent_id, i.c.run_id, i.c.detail)
    wanted = sorted({row.item_id for row in rows})
    found = {row.id: row for row in await conn.execute(select(*columns).where(i.c.id.in_(wanted)))}
    children: dict[int, object] = {}
    builds = [row.id for row in found.values() if row.kind == BUILD]
    if builds:
        query = select(*columns).where(i.c.parent_id.in_(builds), i.c.kind == DELIVER).order_by(i.c.id)
        children = {row.parent_id: row for row in await conn.execute(query)}  # the newest of each build wins
        joined = {row.id: row.plan_id for row in found.values() if row.kind == BUILD and row.id not in children}
        joined = {build: plan for build, plan in joined.items() if plan}
        if joined:  # a build done with a plan whose deliver another build or an adopt made
            query = select(*columns).where(
                i.c.project_id == project_id, i.c.kind == DELIVER, i.c.plan_id.in_(sorted(set(joined.values())))
            )
            by_plan = {row.plan_id: row for row in await conn.execute(query.order_by(i.c.id))}
            children |= {build: by_plan[plan] for build, plan in joined.items() if plan in by_plan}
    return [
        (row, item, children.get(item.id) if item.kind == BUILD else item)
        for row in rows
        if (item := found.get(row.item_id)) is not None
    ]


async def _criteria(conn: AsyncConnection, project_id: int, rows, qa: str) -> dict[tuple[int, str], object]:
    """The criteria of the use cases of ``rows`` by (document, ``ref_key``)."""
    by_document: dict[int, list[str]] = {}
    for row in rows:
        by_document.setdefault(row.document_id, []).append(row.code)
    found = {}
    for document_id, codes in by_document.items():
        read = await verification.criteria_of(conn, project_id, document_id, codes, qa)
        found |= {(document_id, key): criteria for key, criteria in read.items()}
    return found


async def _record(conn: AsyncConnection, project_id: int, row, state: str, evidence: dict) -> bool:
    return await delivery.record(
        conn,
        project_id,
        row.document_id,
        row.code,
        state,
        FROM_DELIVER,
        evidence,
        goal_id=row.goal_id,
        item_id=row.item_id,
    )


async def sync(conn: AsyncConnection, project_id: int) -> int:
    """Settle the ``delivering`` rows of the project's ledger by the state of their work items and the gate of
    delivery, and send back the use cases delivered that a criterion failed after; how many rows changed."""
    from evo_agents.hub.server.autonomy.service.policies import effective_policy  # it imports the Loop's state

    found = await held(conn, project_id)
    if not found and not await verification.delivered_any(conn, project_id):
        return 0
    policy = (await effective_policy(conn, project_id))["loop"]
    qa = (policy.get("delivery") or {}).get("qa") or QA_AGENT
    done = [(row, item, target) for row, item, target in found if target is not None and target.state == DONE]
    releases = await verification.releases(conn, project_id, {target.id: target for _, _, target in done}.values())
    criteria = await _criteria(conn, project_id, [row for row, _, _ in done], qa)
    changed = moved = 0
    for row, item, target in found:
        if target is None and item.state != CANCELLED:
            continue  # a build whose deliver is not made yet
        gone = item if target is None else target
        before = row.evidence if isinstance(row.evidence, dict) else {}
        if gone.state == DONE and target is not None:
            merges, shas = await _merges(conn, project_id, target.plan_id)
            evidence = {"plan": target.plan_id, "merges": merges, "after_sha": shas, "deliver": target.id}
            if item.kind == BUILD:
                evidence["build"] = item.id
            read = criteria.get((row.document_id, ref_key(row.code)))
            detail = target.detail if isinstance(target.detail, dict) else {}
            waits = verification.waiting_on(detail.get("release"), releases.get(target.id, {}), read)
            if "returns" in before:
                evidence["returns"] = before["returns"]
            if waits:
                state, evidence = DELIVERING, {**before, **evidence, "waiting_on": waits}
            else:
                state = DELIVERED
                if read is None or not read.total:
                    evidence["no_acceptance"] = True
                evidence["first_pass"] = not before.get("returns") and not before.get("failed_on_the_way")
        elif gone.state == CANCELLED:
            state, evidence = UNDELIVERED, {"item": gone.id, "cancelled": gone.reason}
        else:
            continue
        if state == DELIVERING and any(wait["on"] == verification.FAILED for wait in evidence["waiting_on"]):
            evidence["failed_on_the_way"] = True
        done_now = await _record(conn, project_id, row, state, evidence)
        changed += int(done_now)
        moved += int(done_now and state == DELIVERED)
    for row, read in await verification.returned(conn, project_id, qa):
        before = row.evidence if isinstance(row.evidence, dict) else {}
        returns = int(before.get("returns") or 0) + 1
        evidence = {**before, "returned": list(read.failed), "returns": returns, "first_pass": False}
        done_now = await _record(conn, project_id, row, UNDELIVERED, evidence)
        changed += int(done_now)
        moved += int(done_now)
    if moved:
        await verification.measure(conn, project_id)
    return changed


__all__ = ["held", "hold", "sync"]
