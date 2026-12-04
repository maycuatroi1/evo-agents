"""A build of the Loop keeps every acceptance criterion of its use cases, or asks their owner (plan
delivered-means-verified, criterion a3).

The author run of a build is told each criterion of each of its use cases by id (``UC ORD-1 ac2``, ``texts``) and asked
to name every id in the acceptance of its plan. When the run ends, the plan the build would deliver (the run's own, or
one that covers the build) is read (``gaps``): a criterion its acceptance does not name, one its non-goals name, or an
open question marked ``blocking: true`` keeps the build from its deliver (``rules.move_build``). The build waits for a
person instead (``waiting_human``, ``acceptance_gap``), and ``ask`` puts a decision of category loop to the owner of the
use cases (the config ``owners`` of the plugin srs for the group of their codes, else the owner of the goal) with two
options:

- ``rewrite``: the build is queued again with the owner's words, and a new author run writes the plan again with them
  (``texts`` carries the words; a plan that covers the build is not taken in its place).
- ``waive``: each criterion the plan leaves out is waived for this version with the owner's words as the reason (a row
  of ``srs_acceptance_results``, as ``hub srs ac waive`` writes), the blocking questions of that revision of the plan
  stand as answered, and the build goes on to its deliver at the next tick.

A criterion waived already is not asked for. A build with no use case, or whose use cases hold no criterion and whose
plan asks nothing blocking, goes on as before. Nothing here changes the ledger of delivery.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import literal

from evo_agents.hub import loop_jobs
from evo_agents.hub.plugin.calls import enabled_in
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.errors import Unprocessable
from evo_agents.hub.server.loop.model import (
    ACCEPTANCE_GAP,
    ASKED,
    BUILD,
    NOTED,
    QUEUED,
    READY,
    RUNNING,
    WAITING_HUMAN,
    Cover,
    Gap,
    ItemView,
    RunView,
    View,
)
from evo_agents.hub.server.loop.runs_of import goal_owner
from evo_agents.hub.server.plugins.service.configs import stored_stacks
from evo_agents.hub.srs.acceptance import criteria
from evo_agents.hub.srs.backlog import names, ref_key
from evo_agents.hub.srs.owners import code_group, owners_of_config
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tables.areas.srs import code_key
from evo_agents.plugins import config as plugin_config

log = logging.getLogger(__name__)

GAP = ACCEPTANCE_GAP
REWRITE, WAIVE = "rewrite", "waive"
SRS = "srs"  # the plugin whose config names the owners of use cases
WAIVED_OUTCOME = "waived"  # srs_acceptance_results.outcome of a waiver
OPTIONS = (
    (
        REWRITE,
        "Write the plan again",
        "a new author run writes the plan again, with your words, naming every criterion",
    ),
    (WAIVE, "Waive them", "the criteria the plan leaves out are waived for this version, your words as the reason"),
)
SHOWN = 20  # criteria and questions a decision lists
QUESTION_CHARS = 300


@dataclass(frozen=True)
class Wanted:
    """A criterion of a use case of a build, not waived: its id in the plan (``UC ORD-1 ac2``), its words, and where its
    result is kept."""

    ref: str
    words: str
    criterion: str
    digest: str
    document_id: int
    version_id: int
    item_id: int


def criterion_ref(code: str, criterion: str) -> str:
    """How a plan names criterion ``criterion`` of use case ``code``: ``UC ORD-1 ac2``."""
    return f"{' '.join(code.split())} {criterion}"


def cases_of(item: ItemView) -> list[tuple[str, int]]:
    """The use cases a build delivers, each (code, version number): those of its group of the backlog, else its own."""
    backlog = item.detail.get("backlog")
    if isinstance(backlog, Mapping):
        found = []
        for case in backlog.get("use_cases") or []:
            if isinstance(case, Mapping) and isinstance(case.get("code"), str) and isinstance(case.get("version"), int):
                found.append((case["code"], case["version"]))
        return found
    if item.use_case and item.srs_version is not None:
        return [(item.use_case, item.srs_version)]
    return []


async def wanted(conn: AsyncConnection, project_id: int, item: ItemView) -> list[Wanted]:
    """The criteria of the use cases of build ``item`` at their versions, in order, but those waived already."""
    return await criteria_of(conn, project_id, item.srs_document_id, cases_of(item))


async def _waived(conn: AsyncConnection, item_ids: Sequence[int]) -> set[tuple[int, str]]:
    """(use case, digest of a criterion's words) of the criteria of ``item_ids`` whose newest result is a waiver, as
    the plugin srs judges them (``srs.service.acceptance.judge``)."""
    if not item_ids:
        return set()
    r = tables.srs.acceptance_results
    query = select(r.c.item_id, r.c.digest, r.c.outcome).where(r.c.item_id.in_(item_ids)).order_by(r.c.id)
    newest = {(item_id, digest): outcome for item_id, digest, outcome in await conn.execute(query)}
    return {key for key, outcome in newest.items() if outcome == WAIVED_OUTCOME}


async def criteria_of(
    conn: AsyncConnection, project_id: int, document_id: int | None, cases: Sequence[tuple[str, int]]
) -> list[Wanted]:
    """The criteria of use cases ``cases`` (code, version number) of document ``document_id``, but those waived."""
    if document_id is None or not cases:
        return []
    s = tables.srs
    v, k, iv = s.versions, s.codes, s.item_versions
    found: list[tuple[str, int, int, list]] = []
    for code, number in cases:
        query = (
            select(v.c.id, iv.c.item_id, iv.c.fields)
            .join_from(iv, v, v.c.id == iv.c.version_id)
            .join(k, k.c.item_id == iv.c.item_id)
            .where(v.c.document_id == document_id, v.c.number == number)
            .where(k.c.project_id == project_id, k.c.code_key == code_key(code))
            .limit(1)
        )
        row = (await conn.execute(query)).first()
        if row is not None:
            found.append((code, row.id, row.item_id, criteria(row.fields)))
    waived = await _waived(conn, sorted({item_id for _, _, item_id, _ in found}))
    listed = []
    for code, version_id, item_id, held in found:
        for c in held:
            if (item_id, c.digest) in waived:
                continue
            listed.append(Wanted(criterion_ref(code, c.id), c.text, c.id, c.digest, document_id, version_id, item_id))
    return listed


def _words(value) -> str:
    """Every string ``value`` holds, in the form refs are compared in."""
    found: list[str] = []

    def walk(inner) -> None:
        if isinstance(inner, str):
            found.append(inner)
        elif isinstance(inner, Mapping):
            for one in inner.values():
                walk(one)
        elif isinstance(inner, list):
            for one in inner:
                walk(one)

    walk(value)
    return ref_key("\n".join(found))


def _question(value) -> str:
    if isinstance(value, Mapping):
        text = next((value[key] for key in ("question", "q", "text", "what") if isinstance(value.get(key), str)), None)
        value = text if text is not None else _words(value)
    return " ".join(str(value).split())[:QUESTION_CHARS]


def blocking_questions(body) -> list[str]:
    """The open questions of plan ``body`` marked ``blocking: true``."""
    listed = body.get("open_questions") if isinstance(body, Mapping) else None
    if not isinstance(listed, list):
        return []
    return [_question(one) for one in listed if isinstance(one, Mapping) and one.get("blocking") is True]


def gap_of(plan_id: str, revision: int, body, criteria: Sequence[Wanted], answered: bool = False) -> Gap | None:
    """What plan ``plan_id`` (``body`` at ``revision``) leaves out of ``criteria``; None when it keeps them all and
    asks nothing blocking. ``answered``: the owner waived this revision, so its blocking questions stand answered."""
    body = body if isinstance(body, Mapping) else {}
    acceptance, non_goals = _words(body.get("acceptance")), _words(body.get("non_goals"))
    dropped = tuple(c.ref for c in criteria if names(non_goals, c.ref))
    missing = tuple(c.ref for c in criteria if c.ref not in dropped and not names(acceptance, c.ref))
    blocking = () if answered else tuple(blocking_questions(body))
    if not (missing or dropped or blocking):
        return None
    return Gap(plan_id, revision, missing, dropped, blocking)


def _plan_of(item: ItemView, runs_by_id: Mapping[int, RunView], covered: Mapping[int, Cover]) -> str | None:
    """The plan build ``item`` would deliver once its author run ended done: the run's own, else one that covers it."""
    if item.kind != BUILD or item.state not in (RUNNING, WAITING_HUMAN) or item.run_id is None:
        return None
    run = runs_by_id.get(item.run_id)
    if run is None or run.state != "done":
        return None
    if run.plan_id is not None:
        return run.plan_id
    cover = covered.get(item.id)
    return cover.plan_id if cover is not None else None


def _answered(item: ItemView) -> tuple | None:
    waived = (item.detail.get("gate") or {}).get("waived") if isinstance(item.detail.get("gate"), Mapping) else None
    return tuple(waived) if isinstance(waived, list) else None


async def gaps(
    conn: AsyncConnection,
    project_id: int,
    items: Iterable[ItemView],
    runs_by_id: Mapping[int, RunView],
    covered: Mapping[int, Cover],
) -> dict[int, Gap]:
    """The gap of each build of ``items`` whose author run ended done, by its id (see the module)."""
    plans = {item.id: (item, plan) for item in items if (plan := _plan_of(item, runs_by_id, covered)) is not None}
    if not plans:
        return {}
    p = tables.plans
    query = select(p.c.plan_id, p.c.revision, p.c.body).where(
        p.c.project_id == project_id, p.c.plan_id.in_(sorted({plan for _, plan in plans.values()}))
    )
    bodies = {row.plan_id: (row.revision, row.body) for row in await conn.execute(query)}
    found: dict[int, Gap] = {}
    for item_id, (item, plan_id) in plans.items():
        if plan_id not in bodies or not cases_of(item):
            continue
        revision, body = bodies[plan_id]
        answered = _answered(item) == (plan_id, revision)
        gap = gap_of(plan_id, revision, body, await wanted(conn, project_id, item), answered)
        if gap is not None:
            found[item_id] = gap
    return found


# The decision to the owner


async def owners(conn: AsyncConnection, project_id: int, item: ItemView) -> list[int]:
    """The members who own the use cases of build ``item``: the config ``owners`` of the plugin srs for the groups of
    their codes, in order, else the owner of the goal."""
    configured = await _config_owners(conn, project_id)
    logins: list[str] = []
    for code, _ in cases_of(item):
        named = configured.get(code_group(code) or "", ())
        logins += [login for login in named if login.lower() not in map(str.lower, logins)]
    found = []
    if logins:
        u = tables.users
        query = select(u.c.id, func.lower(u.c.login)).where(func.lower(u.c.login).in_([x.lower() for x in logins]))
        ids = {login: user_id for user_id, login in await conn.execute(query)}
        found = [ids[login.lower()] for login in logins if login.lower() in ids]
    if not found:
        owner = await goal_owner(conn, item.goal_id)
        found = [owner] if owner is not None else []
    return found


async def _config_owners(conn: AsyncConnection, project_id: int) -> dict[str, tuple[str, ...]]:
    """The config ``owners`` of the plugin srs in project ``project_id``; empty when it is off."""
    plugin = await enabled_in(conn, SRS, project_id)
    if plugin is None:
        return {}
    stacks = await stored_stacks(conn, [plugin.id], project_id, None)
    merged = plugin_config.merge(plugin.manifest.get("config"), stacks.get(plugin.id, []))
    item = merged.fields.get("owners")
    return owners_of_config(item.value if item is not None and not item.secret else None)


def _due(item: ItemView, gap: Gap) -> bool:
    asked = item.detail.get("decision")
    return not (
        isinstance(asked, Mapping) and (asked.get("plan"), asked.get("revision")) == (gap.plan_id, gap.revision)
    )


def _context(item: ItemView, gap: Gap, project: str) -> list[str]:
    cases = ", ".join(f"{code} v{number}" for code, number in cases_of(item))
    lines = [f"Work item #{item.id} (build {item.key}) of the Loop of project {project}: use cases {cases}."]
    lines.append(f"Plan {gap.plan_id}, revision {gap.revision}, would deliver them.")
    if gap.missing:
        lines.append("Its acceptance does not name: " + ", ".join(gap.missing[:SHOWN]))
    if gap.dropped:
        lines.append("Its non-goals name: " + ", ".join(gap.dropped[:SHOWN]))
    if gap.blocking:
        lines += ["Its blocking open questions:", *(f"- {question}" for question in gap.blocking[:SHOWN])]
    return lines


async def ask(conn: AsyncConnection, project_id: int, view: View) -> int:
    """The decision of each build of ``view`` that waits with a gap and has asked none for that revision of its plan,
    in the tick's transaction: how many were asked."""
    from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

    asked = 0
    for item in view.items:
        gap = view.gaps.get(item.id)
        if item.state != WAITING_HUMAN or item.reason != GAP or gap is None or not _due(item, gap):
            continue
        p = tables.projects
        project = await conn.scalar(select(p.c.name).where(p.c.id == project_id))
        people = await owners(conn, project_id, item)
        if item.run_id is None or not people:
            continue
        lines = _context(item, gap, project)
        left = gap.criteria
        what = f"leaves out {', '.join(left[:SHOWN])}" if left else "asks a blocking question"
        question = runs.clip(
            f"The plan of the Loop's build #{item.id} {what}: write the plan again, or waive them for this version?",
            runs.MAX_QUESTION_CHARS,
        )
        options = [{"key": key, "label": label, "description": text} for key, label, text in OPTIONS]
        d = tables.decisions
        values = {"run_id": item.run_id, "project_id": project_id, "category": runs.LOOP_DECISION_CATEGORY}
        values |= {"question": question, "context": "\n".join(lines), "options": options, "asked_of": people[0]}
        decision_id = await conn.scalar(insert(d).values(**values).returning(d.c.id))
        kept = {"id": decision_id, "plan": gap.plan_id, "revision": gap.revision, "criteria": left}
        i = tables.loop_items
        values = {"detail": i.c.detail.op("||")(literal({"decision": kept}, JSONB)), "updated_at": func.now()}
        await conn.execute(update(i).where(i.c.id == item.id).values(values))
        row = {"item_id": item.id, "kind": ASKED, "state": WAITING_HUMAN, "reason": GAP, "detail": kept}
        await conn.execute(insert(tables.loop_item_events).values(**row, run_id=item.run_id))
        for user_id in people:
            await NOTIFIER.notify(
                conn,
                user_id=user_id,
                kind="decision",
                project_id=project_id,
                run_id=item.run_id,
                decision_id=decision_id,
                title=f"The Loop of {project}: a plan leaves out acceptance criteria",
                body=f"{question}\n\n" + "\n".join(lines),
                link=NOTIFIER.decision_link(decision_id),
            )
        asked += 1
    return asked


async def _waive(conn: AsyncConnection, found, refs: Sequence[str], reason: str, user) -> None:
    """Waive the criteria ``refs`` of build ``found`` (a row of loop_items) for their versions, with ``reason``, as
    ``user``."""
    r = tables.srs.acceptance_results
    item = ItemView(
        id=found.id,
        kind=BUILD,
        key="",
        state=WAITING_HUMAN,
        reason=GAP,
        goal_id=None,
        srs_document_id=found.srs_document_id,
        use_case=found.use_case,
        srs_version=found.srs_version,
        detail=found.detail,
    )
    for one in await wanted(conn, found.project_id, item):
        if one.ref not in refs:
            continue
        values = {
            "document_id": one.document_id,
            "item_id": one.item_id,
            "version_id": one.version_id,
            "criterion": one.criterion,
            "digest": one.digest,
            "words": one.words,
            "outcome": "waived",
            "evidence": [],
            "note": reason,
            "recorded_by": user.user_id,
        }
        await conn.execute(insert(r).values(values))


async def answer(conn: AsyncConnection, user, decision_id: int, option: str, text: str | None) -> bool:
    """Do what the owner chose on decision ``decision_id`` of a build waiting with a gap (see the module); False when
    no such build asked it, so the caller answers it as another decision of the Loop. 422 for an answer without
    words, which are the reason of a waiver or what the plan is written again with."""
    i = tables.loop_items
    columns = (i.c.id, i.c.project_id, i.c.detail, i.c.srs_document_id, i.c.use_case, i.c.srs_version)
    query = select(*columns).where(
        i.c.detail["decision"]["id"].astext == str(decision_id), i.c.state == WAITING_HUMAN, i.c.reason == GAP
    )
    found = (await conn.execute(query.with_for_update())).first()
    if found is None:
        return False
    words = " ".join((text or "").split())
    if not words:
        raise Unprocessable(f"decision {decision_id} takes your words with its option: the reason, or the change")
    asked = found.detail.get("decision") or {}
    said = {"decision": decision_id, "answer": option, "by": user.login, "words": words}
    if option == WAIVE:
        await _waive(conn, found, list(asked.get("criteria") or []), words, user)
        gate = {"waived": [asked.get("plan"), asked.get("revision")], **said}
        values = {"detail": i.c.detail.op("||")(literal({"gate": gate}, JSONB))}
        kind, state, reason = NOTED, WAITING_HUMAN, GAP
    else:
        rewrite = {**said, "plan": asked.get("plan"), "criteria": asked.get("criteria") or []}
        # the decision is dropped, so the plan written again asks one of its own even at the same revision
        values = {"detail": i.c.detail.op("||")(literal({"rewrite": rewrite, "decision": None}, JSONB))}
        values |= {"state": QUEUED, "reason": None}
        kind, state, reason = READY, QUEUED, None
    await conn.execute(update(i).where(i.c.id == found.id).values(**values, updated_at=func.now()))
    row = {"item_id": found.id, "kind": kind, "state": state, "reason": reason, "detail": said}
    await conn.execute(insert(tables.loop_item_events).values(row))
    await loop_jobs.defer_tick(conn, found.project_id)
    log.info("loop acceptance gap answered", extra={"item_id": found.id, "decision_id": decision_id, "option": option})
    return True


__all__ = ["GAP", "OPTIONS", "Wanted", "answer", "ask", "blocking_questions", "criterion_ref", "gap_of", "gaps"]
