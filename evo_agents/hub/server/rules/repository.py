"""The rules in the database: tables rules, rule_revisions, rule_recurrences and rule_loads, and the feedback memories
a rule is made from."""

from __future__ import annotations

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

ORDER = {"active": 0, "proposed": 1, "retired": 2}  # how a listing sorts the statuses


def _recurrence_count():
    c = tables.rule_recurrences
    return select(func.count()).where(c.c.rule_id == tables.rules.c.id).scalar_subquery().label("recurrences")


def _select():
    """A rule at a revision, with its project's name and the logins of its person, its author and the writer."""
    r, v = tables.rules, tables.rule_revisions
    owner, author, writer = tables.users.alias("owner"), tables.users.alias("author"), tables.users.alias("writer")
    return (
        select(
            r.c.id,
            r.c.scope,
            r.c.project_id,
            tables.projects.c.name.label("project"),
            r.c.repo,
            r.c.path,
            r.c.owner_id,
            owner.c.login.label("owner"),
            r.c.source,
            r.c.source_ref,
            r.c.memory_id,
            author.c.login.label("author"),
            r.c.created_at,
            v.c.revision,
            v.c.content,
            v.c.status,
            v.c.label,
            v.c.note,
            writer.c.login.label("written_by"),
            v.c.created_at.label("written_at"),
            _recurrence_count(),
        )
        .join_from(r, v, v.c.rule_id == r.c.id)
        .outerjoin(tables.projects, tables.projects.c.id == r.c.project_id)
        .outerjoin(owner, owner.c.id == r.c.owner_id)
        .join(author, author.c.id == r.c.created_by)
        .join(writer, writer.c.id == v.c.created_by)
    )


async def found(conn: AsyncConnection, rule_id: int, revision: int | None = None, *, lock: bool = False):
    """Rule ``rule_id`` at ``revision`` (its newest when None); None when there is no such one. ``lock`` holds its
    row until the transaction ends, so writes of one rule wait for each other."""
    r, v = tables.rules, tables.rule_revisions
    if lock:
        await conn.execute(select(r.c.id).where(r.c.id == rule_id).with_for_update())
    at = r.c.revision if revision is None else revision
    return (await conn.execute(_select().where(r.c.id == rule_id, v.c.revision == at))).first()


async def listed(
    conn: AsyncConnection,
    *,
    owner_id: int | None,
    project_id: int | None,
    scope: str | None = None,
    status: str | None = None,
) -> list:
    """At their newest revision, the personal rules of ``owner_id`` and the rules of project ``project_id`` (each
    when not None), of ``scope`` and ``status`` alone when given: active first, then proposed, then retired, each by
    code."""
    r, v = tables.rules, tables.rule_revisions
    reached = []
    if owner_id is not None:
        reached.append(r.c.owner_id == owner_id)
    if project_id is not None:
        reached.append(r.c.project_id == project_id)
    if not reached:
        return []
    query = _select().where(r.c.revision == v.c.revision, or_(*reached))
    if scope is not None:
        query = query.where(r.c.scope == scope)
    if status is not None:
        query = query.where(v.c.status == status)
    rows = list((await conn.execute(query.order_by(r.c.id))).all())
    return sorted(rows, key=lambda row: ORDER.get(row.status, len(ORDER)))


async def revisions_of(conn: AsyncConnection, rule_id: int) -> list:
    """Every revision of rule ``rule_id``, the oldest first."""
    r, v = tables.rules, tables.rule_revisions
    return list((await conn.execute(_select().where(r.c.id == rule_id).order_by(v.c.revision))).all())


async def recurrences_of(conn: AsyncConnection, rule_id: int, limit: int) -> list:
    """The newest ``limit`` recurrences of rule ``rule_id``, the newest first, with the login of who recorded each."""
    c, u = tables.rule_recurrences, tables.users
    query = (
        select(c.c.number, c.c.evidence, c.c.source, c.c.source_ref, u.c.login.label("recorded_by"), c.c.created_at)
        .select_from(c.outerjoin(u, u.c.id == c.c.created_by))
        .where(c.c.rule_id == rule_id)
        .order_by(c.c.number.desc())
        .limit(limit)
    )
    return list((await conn.execute(query)).all())


async def insert_rule(conn: AsyncConnection, values: dict) -> int:
    """Write a new rule's row (at revision 1); its id."""
    r = tables.rules
    return (await conn.execute(insert(r).values(revision=1, **values).returning(r.c.id))).scalar_one()


async def insert_revision(conn: AsyncConnection, rule_id: int, revision: int, values: dict, writer: int) -> None:
    """Write revision ``revision`` of rule ``rule_id`` (content, status, label, note), and make it the newest."""
    r, v = tables.rules, tables.rule_revisions
    await conn.execute(insert(v).values(rule_id=rule_id, revision=revision, created_by=writer, **values))
    if revision > 1:
        await conn.execute(update(r).where(r.c.id == rule_id).values(revision=revision))


async def add_recurrence(conn: AsyncConnection, rule_id: int, values: dict) -> int:
    """Write the next recurrence of rule ``rule_id``, whose row the caller locked; its number."""
    c = tables.rule_recurrences
    number = int(await conn.scalar(select(func.coalesce(func.max(c.c.number), 0)).where(c.c.rule_id == rule_id))) + 1
    await conn.execute(insert(c).values(rule_id=rule_id, number=number, **values))
    return number


async def feedback_memories(
    conn: AsyncConnection, owner_id: int, name: str, project_id: int | None, location: str | None
) -> list:
    """The feedback memories of ``owner_id`` named ``name`` that are not deleted and no agent's: in project
    ``project_id`` and among their personal ones, at ``location`` alone when given."""
    m = tables.memories
    places = [m.c.scope == "personal"]
    if project_id is not None:
        places.append(m.c.project_id == project_id)
    query = select(m.c.id, m.c.scope, m.c.project_id, m.c.location, m.c.label, m.c.body).where(
        and_(
            m.c.owner_id == owner_id,
            m.c.type == "feedback",
            m.c.name == name,
            m.c.deleted.is_(False),
            m.c.profile_id.is_(None),
            or_(*places),
        )
    )
    if location is not None:
        query = query.where(m.c.location == location)
    return list((await conn.execute(query.order_by(m.c.id))).all())


async def record_loads(conn: AsyncConnection, run_id: int, rows: list[dict]) -> None:
    """Write what the block of run ``run_id`` did with each rule of its scope (``rule_id``, ``revision``,
    ``outcome``); a run built again adds nothing."""
    if rows:
        statement = pg_insert(tables.rule_loads).values([{"run_id": run_id, **row} for row in rows])
        await conn.execute(statement.on_conflict_do_nothing())


async def loads_of(conn: AsyncConnection, rule_id: int, limit: int) -> list:
    """The newest ``limit`` loads of rule ``rule_id``, the newest first: the run, its project, the revision read and
    the outcome."""
    c, r, p = tables.rule_loads, tables.runs, tables.projects
    query = (
        select(c.c.run_id, p.c.name.label("project"), c.c.revision, c.c.outcome, c.c.loaded_at)
        .select_from(c.join(r, r.c.id == c.c.run_id).join(p, p.c.id == r.c.project_id))
        .where(c.c.rule_id == rule_id)
        .order_by(c.c.loaded_at.desc(), c.c.run_id.desc())
        .limit(limit)
    )
    return list((await conn.execute(query)).all())


async def load_counts(conn: AsyncConnection, rule_id: int) -> dict[str, int]:
    """How many runs loaded rule ``rule_id`` and how many cut it, by outcome."""
    c = tables.rule_loads
    query = select(c.c.outcome, func.count()).where(c.c.rule_id == rule_id).group_by(c.c.outcome)
    return {outcome: int(count) for outcome, count in await conn.execute(query)}
