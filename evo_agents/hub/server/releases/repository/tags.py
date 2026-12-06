"""The SQL of the tags a release cycle follows (release_tags): reading them, following a tag a person pushed or the
hub made, and keeping what the hub read of a tag's CI; and what the tags and the stops of a project's cycles came to
over the last days (``stats``)."""

from __future__ import annotations

from sqlalchemy import and_, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def tags_of(conn: AsyncConnection, cycle_id: int) -> list:
    t = tables.release_tags
    return list((await conn.execute(select(t).where(t.c.cycle_id == cycle_id).order_by(t.c.id))).all())


async def tags_of_cycles(conn: AsyncConnection, cycle_ids: list[int]) -> list:
    t = tables.release_tags
    return list((await conn.execute(select(t).where(t.c.cycle_id.in_(cycle_ids)).order_by(t.c.id))).all())


async def tag_names(conn: AsyncConnection, cycle_id: int) -> list[str]:
    t = tables.release_tags
    return list((await conn.execute(select(t.c.tag).where(t.c.cycle_id == cycle_id))).scalars().all())


async def tag_of(conn: AsyncConnection, cycle_id: int, tag: str | None):
    t = tables.release_tags
    query = select(t).where(t.c.cycle_id == cycle_id, t.c.tag == tag)
    return (await conn.execute(query)).one_or_none()


async def tag_row(conn: AsyncConnection, tag_id: int):
    t = tables.release_tags
    return (await conn.execute(select(t).where(t.c.id == tag_id))).one()


async def insert_tag(conn: AsyncConnection, cycle_id: int, values: dict) -> None:
    await conn.execute(insert(tables.release_tags).values(cycle_id=cycle_id, checked_at=func.now(), **values))


async def follow(conn: AsyncConnection, cycle_id: int, tag: str, commit: str) -> bool:
    t = tables.release_tags
    made = upsert(t).values(cycle_id=cycle_id, tag=tag, commit=commit).on_conflict_do_nothing()
    return (await conn.execute(made.returning(t.c.id))).scalar_one_or_none() is not None


async def follow_tagged(conn: AsyncConnection, cycle_id: int, tag: str, commit: str, run_id: int) -> None:
    t = tables.release_tags
    followed = upsert(t).values(cycle_id=cycle_id, tag=tag, commit=commit, run_id=run_id)
    await conn.execute(  # a watch that saw the tag before this pass followed it as a person's: it is the run's
        followed.on_conflict_do_update(constraint="release_tags_cycle_id_tag_key", set_={"run_id": run_id})
    )


async def save_tag(conn: AsyncConnection, tag_id: int, *, watch_now: bool = False, **values) -> None:
    t = tables.release_tags
    if watch_now:
        values["watched_since"] = func.now()
    await conn.execute(update(t).where(t.c.id == tag_id).values(checked_at=func.now(), **values))


async def watch_again(conn: AsyncConnection, tag_id: int, ci_state: str) -> None:
    t = tables.release_tags
    await conn.execute(
        update(t).where(t.c.id == tag_id).values(ci_state=ci_state, watched_since=func.now(), problem=None)
    )


async def stats(conn: AsyncConnection, project_id: int, days: int):
    t, c, d = tables.release_tags, tables.release_cycles, tables.decisions
    since = func.now() - func.make_interval(0, 0, 0, days)
    first = and_(t.c.ci_state == "passed", t.c.reruns == 0, func.coalesce(t.c.run_attempt, 1) == 1)
    asked = (
        select(func.count())
        .select_from(d)
        .where(d.c.project_id == project_id, d.c.category == "release", d.c.asked_at >= since)
        .scalar_subquery()
    )
    query = (
        select(
            func.count().label("tags"),
            func.count().filter(t.c.ci_state.in_(("passed", "failed", "timeout"))).label("settled"),
            func.count().filter(first).label("green_first"),
            asked.label("decisions"),
        )
        .select_from(t)
        .join(c, c.c.id == t.c.cycle_id)
        .where(c.c.project_id == project_id, t.c.run_id.is_not(None), t.c.created_at >= since)
    )
    return (await conn.execute(query)).one()
