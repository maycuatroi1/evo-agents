"""The rules: who may read and write them (a person their personal rules; a reader of a project its rules, through the
read rule of its labels; a writer of the project the writes), what a rule shows and what a write checks and records."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import rules
from evo_agents.hub.memory.core import AGENT_SINK
from evo_agents.hub.memory.files import FRONTMATTER
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.scope import Noun, ProjectScope
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.rules import repository
from evo_agents.hub.server.rules.models import (
    Rule,
    RuleLoad,
    RuleNew,
    RuleRecurrence,
    RuleRevision,
    RuleShown,
    RuleStatusChange,
    RuleWrite,
)
from evo_agents.hub.server.security import WEB, Principal

log = logging.getLogger(__name__)

NOUN = Noun("a rule", "the rules")
READERS = ProjectScope("reader", NOUN)
WRITERS = ProjectScope("writer", NOUN)


# Reading


def view(row) -> Rule:
    return Rule(
        code=rules.code(row.id),
        number=row.id,
        scope=row.scope,
        project=row.project,
        repo=row.repo,
        path=row.path,
        owner=row.owner,
        content=row.content,
        status=row.status,
        source=row.source,
        source_ref=row.source_ref,
        memory_id=row.memory_id,
        label=dict(row.label),
        author=row.author,
        revision=row.revision,
        recurrences=row.recurrences,
        note=row.note,
        written_by=row.written_by,
        created_at=row.created_at,
        written_at=row.written_at,
    )


def fields_of(row) -> dict:
    """The fields of rule ``row`` a revision holds (``rules.FIELDS``)."""
    return {"content": row.content, "status": row.status, "label": dict(row.label)}


def through(user: Principal, sink: str | None) -> str | None:
    """The sink a read goes through: the one named; else none for a web session (the member reads by their grant)
    and Claude Code's for a machine token, as for memories."""
    if sink is not None:
        return sink
    return None if user.kind == WEB else AGENT_SINK


def readable(access: ProjectAccess, label, sink: str | None) -> bool:
    """The read rule of a project's rule: its label passes the member's grant, and ``sink`` when one takes part."""
    if sink is None:
        return access.rules.visible_by_grant(label, access.max_level)
    return access.visible(label, sink)


def personal_allowed(user: Principal) -> bool:
    """Personal rules are their owner's alone, and never read or written by a scoped token (the agent of a run)."""
    return user.scope is None


async def _project(conn: AsyncConnection, user: Principal, project: str, *, write: bool) -> ProjectAccess:
    """``user``'s access to ``project`` once they may read (or write) its rules: 404 without a grant, 403 without the
    role."""
    return await (WRITERS if write else READERS).check(conn, user, project)


async def _held(conn: AsyncConnection, user: Principal, ref: str, *, write: bool, sink: str | None = None, lock=False):
    """(rule ``ref`` at its newest revision, the caller's access to its project or None for a personal one), once the
    caller may read it (404 otherwise, as for a rule that is not) and write it when ``write`` (403 otherwise)."""
    missing = NotFound(f"no rule {ref} that you can see on this hub: see `evo-agents hub rule list`")
    row = await repository.found(conn, rules.number_of(ref), lock=lock)
    if row is None:
        raise missing
    if row.scope == rules.PERSONAL:
        if row.owner_id != user.user_id or not personal_allowed(user):
            raise missing
        return row, None
    access = await project_access(conn, user, row.project)
    if READERS.refusal(user, access) is not None or not readable(access, row.label, through(user, sink)):
        raise missing
    if write:
        refused = WRITERS.refusal(user, access)
        if refused is not None:
            raise Forbidden(refused)
    return row, access


async def listed(
    conn: AsyncConnection,
    user: Principal,
    project: str | None,
    scope: str | None = None,
    status: str | None = None,
    sink: str | None = None,
) -> list[Rule]:
    """The rules the caller sees: their personal ones, and those of ``project`` when named (404 without a grant), of
    ``scope`` and ``status`` alone when given; active first, then proposed, then retired, each by code."""
    access = await _project(conn, user, project, write=False) if project is not None else None
    owner_id = user.user_id if personal_allowed(user) and scope in (None, rules.PERSONAL) else None
    project_id = access.project_id if access is not None and scope != rules.PERSONAL else None
    rows = await repository.listed(conn, owner_id=owner_id, project_id=project_id, scope=scope, status=status)
    seen = through(user, sink)
    return [
        view(row) for row in rows if access is None or row.owner_id is not None or readable(access, row.label, seen)
    ]


async def shown(conn: AsyncConnection, user: Principal, ref: str, sink: str | None = None) -> RuleShown:
    """Rule ``ref`` with its revisions and its newest recurrences."""
    row, _ = await _held(conn, user, ref, write=False, sink=sink)
    history, before = [], {}
    for revision in await repository.revisions_of(conn, row.id):
        after = fields_of(revision)
        history.append(
            RuleRevision(
                revision=revision.revision,
                status=revision.status,
                note=revision.note,
                written_by=revision.written_by,
                written_at=revision.written_at,
                changed=rules.changed(before, after),
            )
        )
        before = after
    recurrences = [
        RuleRecurrence(**recurrence._mapping)
        for recurrence in await repository.recurrences_of(conn, row.id, rules.SHOWN_RECURRENCES)
    ]
    counts = await repository.load_counts(conn, row.id)
    loads = [RuleLoad(**load._mapping) for load in await repository.loads_of(conn, row.id, rules.SHOWN_LOADS)]
    return RuleShown(
        **view(row).model_dump(),
        revisions=history[::-1],
        recurrence_list=recurrences,
        loads=counts.get(rules.LOADED, 0),
        cuts=counts.get(rules.CUT, 0),
        load_list=loads,
    )


async def active_in_scope(conn: AsyncConnection, owner_id: int | None, project_id: int | None, repos: set[str]):
    """The active rules a run or a session reaches, at their newest revision: the personal ones of ``owner_id``, and
    of project ``project_id`` those of the project and those of a repo in ``repos``; in no order. The caller checks
    the labels."""
    rows = await repository.listed(conn, owner_id=owner_id, project_id=project_id, status=rules.ACTIVE)
    return [row for row in rows if row.scope != rules.REPO or row.repo in repos]


async def record_loads(conn: AsyncConnection, run_id: int, loaded: list, cut: list) -> None:
    """Record, for run ``run_id``, the rules its block holds (``loaded``) and those its budget left out (``cut``)."""
    rows = [
        {"rule_id": row.id, "revision": row.revision, "outcome": outcome}
        for outcome, held in ((rules.LOADED, loaded), (rules.CUT, cut))
        for row in held
    ]
    await repository.record_loads(conn, run_id, rows)


# Writing


async def _record(conn: AsyncConnection, user: Principal, access: ProjectAccess | None, action: str, row, keys) -> None:
    """The audit row of a revision of rule ``row``: in its project, or outside any for a personal one; never a
    value."""
    where = f"{access.name}/" if access is not None else "personal "
    target = f"{where}rule {rules.code(row.id)} revision={row.revision} fields={','.join(keys)}"
    auditor = Auditor.of(conn, user, access) if access is not None else Auditor(conn, None, user)
    await auditor.record(action, target)


async def _from_memory(conn: AsyncConnection, user: Principal, body: RuleNew, project_id: int | None):
    """The feedback memory of the caller ``body.from_memory`` names (422 when there is none, or several and no
    ``memory_location``)."""
    name = body.from_memory or ""
    found = await repository.feedback_memories(conn, user.user_id, name, project_id, body.memory_location)
    if not found:
        raise Unprocessable(f"you have no feedback memory {name}: see `evo-agents hub memory list`")
    if len(found) > 1:
        places = ", ".join(sorted({row.location for row in found}))
        raise Unprocessable(
            f"{len(found)} feedback memories of yours are named {name} ({places}): name one with memory_location"
        )
    return found[0]


def _content_of(memory) -> str:
    """What a rule made from ``memory`` says: its body without the frontmatter (422 when that is blank or too long)."""
    content = FRONTMATTER.sub("", memory.body, count=1).strip()
    if not content:
        raise Unprocessable("the memory says nothing below its frontmatter: give the rule's content")
    if len(content) > rules.MAX_CONTENT_CHARS:
        raise Unprocessable(
            f"the memory is {len(content)} characters below its frontmatter, and a rule is at most "
            f"{rules.MAX_CONTENT_CHARS}: give the rule's content"
        )
    return content


async def create(conn: AsyncConnection, user: Principal, body: RuleNew) -> Rule:
    """Make a rule at revision 1: a personal one for the caller (never by a scoped token), or one of a project or a
    repo by a writer of the project. ``from_memory`` makes it from a feedback memory of the caller, which it links."""
    access = None
    if body.scope == rules.PERSONAL:
        if not personal_allowed(user):
            raise Forbidden("the agent of a run never writes a personal rule")
    else:
        access = await _project(conn, user, body.project, write=True)  # pyright: ignore[reportArgumentType]
    memory = None
    if body.from_memory is not None:
        memory = await _from_memory(conn, user, body, access.project_id if access is not None else None)
    content = body.content if body.content is not None else _content_of(memory)
    held_label = dict(memory.label) if memory is not None and memory.label is not None else None
    if access is not None:
        label = access.push_label(body.label if body.label is not None else held_label)
    else:
        label = body.label if body.label is not None else (held_label or {})
    source, source_ref = body.source, body.source_ref
    if memory is not None and source == rules.MANUAL:
        source = rules.MEMORY
        source_ref = source_ref or f"memory:{memory.id}"
    rule_id = await repository.insert_rule(
        conn,
        {
            "scope": body.scope,
            "project_id": access.project_id if access is not None else None,
            "owner_id": user.user_id if access is None else None,
            "repo": body.repo,
            "path": body.path,
            "source": source,
            "source_ref": source_ref,
            "memory_id": memory.id if memory is not None else None,
            "created_by": user.user_id,
        },
    )
    values = {"content": content, "status": body.status, "label": label, "note": body.note}
    await repository.insert_revision(conn, rule_id, 1, values, user.user_id)
    row = await repository.found(conn, rule_id)
    await _record(conn, user, access, audit.RULE_SET, row, rules.FIELDS)
    log.info("rule made", extra={"rule": rules.code(rule_id), "scope": body.scope})
    return view(row)


async def _revise(
    conn: AsyncConnection,
    user: Principal,
    ref: str,
    if_revision: int | None,
    action: str,
    next_fields,
    note: str | None,
) -> tuple[Rule, bool]:
    """Write the next revision of rule ``ref``, whose fields ``next_fields(row, access)`` gives, while it is at
    ``if_revision`` (409 otherwise); (the rule now, whether a revision was written)."""
    row, access = await _held(conn, user, ref, write=True, lock=True)
    if if_revision is not None and if_revision != row.revision:
        raise Conflict(f"rule {ref} is at revision {row.revision}, not {if_revision}; nothing changed")
    before, after = fields_of(row), next_fields(row, access)
    keys = rules.changed(before, after)
    if not keys:
        return view(row), False
    await repository.insert_revision(conn, row.id, row.revision + 1, {**after, "note": note}, user.user_id)
    row = await repository.found(conn, row.id)
    await _record(conn, user, access, action, row, keys)
    log.info("rule written", extra={"rule": ref, "revision": row.revision, "action": action})
    return view(row), True


async def put(conn: AsyncConnection, user: Principal, ref: str, body: RuleWrite) -> tuple[Rule, bool]:
    """Write rule ``ref``'s content or label as its next revision; what ``body`` leaves out is kept."""

    def next_fields(row, access: ProjectAccess | None) -> dict:
        label = dict(row.label) if body.label is None else body.label
        if access is not None:
            label = access.push_label(label)
        content = row.content if body.content is None else body.content
        return {"content": content, "status": row.status, "label": label}

    return await _revise(conn, user, ref, body.if_revision, audit.RULE_SET, next_fields, body.note)


async def accept(conn: AsyncConnection, user: Principal, ref: str, body: RuleStatusChange) -> tuple[Rule, bool]:
    """Make rule ``ref`` active, from proposed or retired; 409 when it is active already."""

    def next_fields(row, access: ProjectAccess | None) -> dict:
        if row.status == rules.ACTIVE:
            raise Conflict(f"rule {ref} is active already; nothing changed")
        return {**fields_of(row), "status": rules.ACTIVE}

    return await _revise(conn, user, ref, body.if_revision, audit.RULE_ACCEPT, next_fields, body.note)


async def retire(conn: AsyncConnection, user: Principal, ref: str, body: RuleStatusChange) -> tuple[Rule, bool]:
    """Retire rule ``ref``, which stays with its history and its code; 409 when it is retired already."""

    def next_fields(row, access: ProjectAccess | None) -> dict:
        if row.status == rules.RETIRED:
            raise Conflict(f"rule {ref} is retired already; nothing changed")
        return {**fields_of(row), "status": rules.RETIRED}

    return await _revise(conn, user, ref, body.if_revision, audit.RULE_RETIRE, next_fields, body.note)
