"""Every SQL statement of the feature docs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, func, insert, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.base.versions import VersionedStore
from evo_agents.hub.server.docs.models import DocsError, DocumentRow, Draft, ImageRef, KgDocument, VersionRow
from evo_agents.hub.tables import core as tables


def _documents_query(project_id: int):
    d, v, u = tables.docs.documents, tables.docs.versions, tables.users
    creator, author = u.alias("creator"), u.alias("author")
    archiver, sandboxer = u.alias("archiver"), u.alias("sandboxer")
    return (
        select(
            d.c.id,
            d.c.slug,
            d.c.title,
            d.c.label,
            d.c.latest_version,
            creator.c.login.label("created_by"),
            d.c.created_at,
            author.c.login.label("updated_by"),
            d.c.updated_at,
            v.c.format,
            d.c.archived_at,
            select(archiver.c.login).where(archiver.c.id == d.c.archived_by).scalar_subquery().label("archived_by"),
            d.c.sandboxed_at,
            select(sandboxer.c.login).where(sandboxer.c.id == d.c.sandboxed_by).scalar_subquery().label("sandboxed_by"),
            d.c.folder,
        )
        .select_from(
            d.join(creator, creator.c.id == d.c.created_by)
            .join(v, (v.c.document_id == d.c.id) & (v.c.number == d.c.latest_version))
            .join(author, author.c.id == v.c.author_id)
        )
        .where(d.c.project_id == project_id)
    )


async def documents(conn: AsyncConnection, project_id: int) -> list[DocumentRow]:
    d = tables.docs.documents
    rows = await conn.execute(_documents_query(project_id).order_by(d.c.title, d.c.slug))
    return [DocumentRow(**row._mapping) for row in rows]


async def labels(conn: AsyncConnection, project_id: int) -> list[dict]:
    d = tables.docs.documents
    return list((await conn.execute(select(d.c.label).where(d.c.project_id == project_id).distinct())).scalars())


@dataclass(frozen=True)
class Shown:
    project_id: int
    labels: list[dict]
    archived: bool
    sandboxed: bool

    def base(self) -> list[ColumnElement[bool]]:
        d = tables.docs.documents
        where = [d.c.project_id == self.project_id, d.c.label.in_(self.labels)]
        if not self.archived:
            where.append(d.c.archived_at.is_(None))
        if not self.sandboxed:
            where.append(d.c.sandboxed_at.is_(None))
        return where

    def folder(self, path: str) -> list[ColumnElement[bool]]:
        d = tables.docs.documents
        return [*self.base(), d.c.folder == path if path else d.c.folder.is_(None)]

    def under(self, path: str) -> list[ColumnElement[bool]]:
        d = tables.docs.documents
        if not path:
            return [*self.base(), d.c.folder.is_not(None)]
        return [*self.base(), d.c.folder.startswith(f"{path}/", autoescape=True)]

    def search(self, path: str, words: str) -> list[ColumnElement[bool]]:
        d = tables.docs.documents
        where = self.base()
        if path:
            where.append(or_(d.c.folder == path, d.c.folder.startswith(f"{path}/", autoescape=True)))
        found = or_(d.c.title.icontains(words, autoescape=True), d.c.slug.icontains(words, autoescape=True))
        return [*where, found]


async def page(
    conn: AsyncConnection, project_id: int, where: list, after: tuple[datetime, int] | None, limit: int
) -> list[DocumentRow]:
    d = tables.docs.documents
    query = _documents_query(project_id).where(*where)
    if after is not None:
        query = query.where(tuple_(d.c.updated_at, d.c.id) < tuple_(*after))
    query = query.order_by(d.c.updated_at.desc(), d.c.id.desc()).limit(limit)
    return [DocumentRow(**row._mapping) for row in await conn.execute(query)]


async def count(conn: AsyncConnection, where: list) -> int:
    d = tables.docs.documents
    return (await conn.execute(select(func.count()).select_from(d).where(*where))).scalar_one()


async def folders(conn: AsyncConnection, where: list) -> list[tuple[str, int, datetime]]:
    d = tables.docs.documents
    query = select(d.c.folder, func.count(), func.max(d.c.updated_at)).where(*where).group_by(d.c.folder)
    return [(row[0], row[1], row[2]) for row in await conn.execute(query)]


async def set_folder(conn: AsyncConnection, project_id: int, slug: str, folder: str | None) -> bool:
    d = tables.docs.documents
    moved = (
        update(d)
        .values(folder=folder)
        .where(d.c.project_id == project_id, d.c.slug == slug, d.c.folder.is_distinct_from(folder))
    )
    return (await conn.execute(moved)).rowcount > 0


async def find(conn: AsyncConnection, project_id: int, slug: str, *, lock: bool = False) -> DocumentRow | None:
    d = tables.docs.documents
    if lock:
        held = select(d.c.id).where(d.c.project_id == project_id, d.c.slug == slug).with_for_update()
        await conn.execute(held)
    row = (await conn.execute(_documents_query(project_id).where(d.c.slug == slug))).first()
    return None if row is None else DocumentRow(**row._mapping)


async def set_archived(conn: AsyncConnection, document_id: int, archived_by: int | None) -> None:
    d = tables.docs.documents
    archived_at = func.now() if archived_by is not None else None
    await conn.execute(update(d).values(archived_at=archived_at, archived_by=archived_by).where(d.c.id == document_id))


def _versions_query(document_id: int):
    v, u = tables.docs.versions, tables.users
    return (
        select(v.c.id, v.c.number, v.c.title, v.c.summary, u.c.login.label("author"), v.c.created_at, v.c.format)
        .join_from(v, u, u.c.id == v.c.author_id)
        .where(v.c.document_id == document_id)
    )


async def versions(conn: AsyncConnection, document_id: int) -> list[VersionRow]:
    query = _versions_query(document_id).order_by(tables.docs.versions.c.number.desc())
    return [VersionRow(**row._mapping) for row in await conn.execute(query)]


async def images_of(conn: AsyncConnection, version_id: int) -> list[ImageRef]:
    k, i = tables.docs.version_images, tables.docs.images
    query = (
        select(k.c.name, k.c.sha256, i.c.media_type, i.c.size)
        .join_from(k, i, (i.c.project_id == k.c.project_id) & (i.c.sha256 == k.c.sha256))
        .where(k.c.version_id == version_id)
        .order_by(k.c.name)
    )
    return [ImageRef(**row._mapping) for row in await conn.execute(query)]


async def version(conn: AsyncConnection, document_id: int, number: int) -> VersionRow | None:
    v = tables.docs.versions
    query = _versions_query(document_id).add_columns(v.c.body).where(v.c.number == number)
    row = (await conn.execute(query)).first()
    return None if row is None else VersionRow(**row._mapping, images=await images_of(conn, row.id))


async def kg_documents(conn: AsyncConnection, project_id: int) -> list[KgDocument]:
    d, v, u = tables.docs.documents, tables.docs.versions, tables.users
    query = (
        select(
            d.c.slug,
            v.c.title,
            d.c.label,
            v.c.number.label("version"),
            u.c.login.label("author"),
            v.c.body,
            v.c.created_at.label("updated_at"),
            v.c.format,
        )
        .select_from(
            d.join(v, (v.c.document_id == d.c.id) & (v.c.number == d.c.latest_version)).join(u, u.c.id == v.c.author_id)
        )
        .where(d.c.project_id == project_id, d.c.archived_at.is_(None))
        .order_by(d.c.slug)
    )
    return [KgDocument(**row._mapping) for row in await conn.execute(query)]


async def kg_frame(conn: AsyncConnection, project_id: int) -> tuple[list[str], dict | None]:
    p, c = tables.projects, tables.kg_configs
    levels = await conn.scalar(select(p.c.levels).where(p.c.id == project_id))
    ontology = await conn.scalar(select(c.c.ontology).where(c.c.project_id == project_id))
    return list(levels or []), ontology if isinstance(ontology, dict) else None


async def shows_image(conn: AsyncConnection, document_id: int, sha256: str) -> tuple[str, int] | None:
    k, v, i = tables.docs.version_images, tables.docs.versions, tables.docs.images
    query = (
        select(i.c.media_type, i.c.size)
        .join_from(k, v, v.c.id == k.c.version_id)
        .join(i, (i.c.project_id == k.c.project_id) & (i.c.sha256 == k.c.sha256))
        .where(v.c.document_id == document_id, k.c.sha256 == sha256)
        .limit(1)
    )
    row = (await conn.execute(query)).first()
    return None if row is None else (row.media_type, row.size)


async def project_images(conn: AsyncConnection, project_id: int, sha256s: set[str]) -> set[str]:
    i = tables.docs.images
    query = select(i.c.sha256).where(i.c.project_id == project_id, i.c.sha256.in_(sha256s or [""]))
    return set((await conn.execute(query)).scalars())


async def record_image(conn: AsyncConnection, project_id: int, user_id: int, found: dict) -> bool:
    i = tables.docs.images
    added = (
        pg_insert(i)
        .values(project_id=project_id, uploaded_by=user_id, **found)
        .on_conflict_do_nothing(index_elements=[i.c.project_id, i.c.sha256])
        .returning(i.c.sha256)
    )
    return (await conn.execute(added)).first() is not None


async def user_id_of(conn: AsyncConnection, login: str) -> int | None:
    return (await conn.execute(select(tables.users.c.id).where(tables.users.c.login == login))).scalar_one_or_none()


async def run_of(conn: AsyncConnection, run_id: int) -> Any:
    r = tables.runs
    return (await conn.execute(select(r.c.kind, r.c.dispatched_by).where(r.c.id == run_id))).one()


class DocumentStore(VersionedStore[str, DocumentRow]):
    noun = "document"

    def __init__(self, project_id: int, project: str):
        self.project_id, self.project = project_id, project

    async def held(self, conn: AsyncConnection, key: str) -> DocumentRow | None:
        return await find(conn, self.project_id, key, lock=True)

    def version_of(self, row: DocumentRow) -> int:
        return row.latest_version

    def missing(self, key: str, base: int) -> Exception:
        return DocsError(409, f"document {key} of project {self.project} does not exist: save it without a base")

    def refusal(self, stale: list) -> Exception:
        return DocsError(
            409,
            f"{'; '.join(map(str, stale))}: someone saved it since you read it; read it again and save on the newer "
            "version",
        )

    async def check(self, conn: AsyncConnection, key: str, row: DocumentRow | None, base: int | None) -> None:
        if row is not None and base == 0:
            raise DocsError(409, f"document {key} exists already in project {self.project}: pick another slug")
        await super().check(conn, key, row, base)

    def unchanged(self, row: DocumentRow, values: Draft) -> bool:
        return values.same_as_latest

    async def insert(
        self, conn: AsyncConnection, key: str, row: DocumentRow | None, version: int, values: Draft
    ) -> None:
        d = tables.docs.documents
        if row is None:
            created = {"project_id": self.project_id, "slug": key, "title": values.content["title"]}
            created |= {"label": values.label, "latest_version": version, "created_by": values.author_id}
            document_id = (await conn.execute(insert(d).values(**created).returning(d.c.id))).scalar_one()
            await self._write_version(conn, document_id, version, values)
            return
        await self._write_version(conn, row.id, version, values)
        changed = {"title": values.content["title"], "latest_version": version, "updated_at": func.now()}
        await conn.execute(update(d).values(**changed).where(d.c.id == row.id))

    async def _write_version(self, conn: AsyncConnection, document_id: int, number: int, values: Draft) -> None:
        v = tables.docs.versions
        written = {"document_id": document_id, "number": number, "author_id": values.author_id, **values.content}
        version_id = (await conn.execute(insert(v).values(written).returning(v.c.id))).scalar_one()
        if values.images:
            rows = [
                {"version_id": version_id, "name": name, "project_id": self.project_id, "sha256": sha256}
                for name, sha256 in values.images.items()
            ]
            await conn.execute(insert(tables.docs.version_images), rows)
