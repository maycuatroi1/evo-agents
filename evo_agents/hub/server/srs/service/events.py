"""The events ``srs.version.approved`` and ``srs.use_case.approved``, and what the plugin's handlers of them call."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import feature_rule, hub_events
from evo_agents.hub.plugin import events as plugin_events
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.srs.models.diff import diff
from evo_agents.hub.server.srs.models.doc import Document, Item
from evo_agents.hub.server.srs.repository import revisions, store
from evo_agents.hub.server.srs.repository.store import DocumentRow, VersionRow
from evo_agents.hub.server.srs.service import auto_tasks
from evo_agents.hub.server.srs.service.use_case_reviews import APPROVED as APPROVED_STATE
from evo_agents.hub.server.srs.service.use_case_reviews import REMOVED, CaseState

APPROVED = hub_events.SRS_APPROVED
USE_CASE_APPROVED = hub_events.SRS_USE_CASE_APPROVED
ADDED, CHANGED, DROPPED = "added", "changed", "dropped"
_CHANGES = {"added": ADDED, "changed": CHANGED, "moved": CHANGED, "removed": DROPPED}


def item_changes(old: Document | None, new: Document) -> dict[str, dict[str, list[str]]]:
    if old is None:
        changes = [(item.kind, item.code, ADDED) for item in new.items]
    else:
        changes = [(change.kind, change.code, _CHANGES[change.change]) for change in diff(old, new)]
    found: dict[str, dict[str, list[str]]] = {ADDED: {}, CHANGED: {}, DROPPED: {}}
    for kind, code, what in changes:
        codes = found[what].setdefault(kind, []) if code else None
        if codes is not None and code not in codes:
            codes.append(code)
    return found


async def version_approved(
    conn: AsyncConnection,
    project_id: int,
    doc: DocumentRow,
    version: VersionRow,
    previous: int | None,
    approver: Principal,
) -> int:
    now = await store.snapshot(conn, version)
    before = await store.snapshot(conn, await store.version(conn, doc, previous)) if previous else None
    payload = {
        "v": hub_events.VERSION,
        "document": doc.slug,
        "document_id": doc.id,
        "version": version.number,
        "version_id": version.id,
        "previous": previous,
        "approver": approver.login,
        "approver_id": approver.user_id,
        "items": item_changes(before.doc if before else None, now.doc),
    }
    return await plugin_events.emit(conn, APPROVED, project_id, payload)


def _parent(doc: Document, item: Item) -> str | None:
    if item.parent is None:
        return None
    parent = doc.items[item.parent]
    return parent.code or parent.title


async def _home(conn: AsyncConnection, doc: DocumentRow, version: VersionRow, key: str) -> tuple[Document, Item] | None:
    for number in await store.numbers_before(conn, doc.id, version.number):
        content = (await store.snapshot(conn, await store.version(conn, doc, number))).doc
        item = next((item for item in content.items if item.key == key), None)
        if item is not None:
            return content, item
    return None


@dataclass(frozen=True)
class Released:
    case: CaseState
    release_id: int
    rev: int


async def use_cases_released(
    conn: AsyncConnection,
    project_id: int,
    doc: DocumentRow,
    version: VersionRow,
    approver: Principal,
    cases: Sequence[CaseState],
) -> list[Released]:
    found = [case for case in cases if case.state == APPROVED_STATE and case.rev is not None]
    if not found:
        return []
    known = await revisions.history(conn, doc.id)
    now = (await store.snapshot(conn, version)).doc
    made = []
    for case in found:
        revision = known.at(case.key, version.number)
        before = known.release(case.key)
        if revision is None or (before is not None and before.rev >= revision.rev):
            continue
        change = known.change(case.key, revision)
        release_id = await revisions.release(conn, doc.id, revision, version.id, change, approver.user_id)
        if release_id is not None:
            made.append((case, revision, before, change, release_id))
    batch = [release_id for *_, release_id in made]
    done = []
    for case, revision, before, change, release_id in made:
        held = (now, next((item for item in now.items if item.key == case.key), None))
        if case.change == REMOVED or held[1] is None:
            held = await _home(conn, doc, version, case.key) or (now, None)
        home, item = held
        payload = {
            "v": hub_events.VERSION,
            "document": doc.slug,
            "document_id": doc.id,
            "version": version.number,
            "version_id": version.id,
            "code": case.code,
            "key": case.key,
            "change": case.change,
            "release": change,
            "release_id": release_id,
            "batch": batch,
            "rev": revision.rev,
            "previous_rev": before.rev if before is not None else None,
            "previous_version": before.version if before is not None else None,
            "parent": _parent(home, item) if item else None,
            "claim": item.fields.get("claim") if item else None,
            "approver": approver.login,
            "approver_id": approver.user_id,
        }
        await plugin_events.emit(conn, USE_CASE_APPROVED, project_id, payload)
        done.append(Released(case, release_id, revision.rev))
    return done


async def tasks_since(conn: AsyncConnection, project_id: int, document_id: int, version: int) -> bool:
    decided_at = await store.decided_at(conn, document_id, version)
    since = await feature_rule.on_since(conn, auto_tasks.TASKS, project_id)
    return since is not None and decided_at is not None and since > decided_at


__all__ = [
    "APPROVED",
    "USE_CASE_APPROVED",
    "Released",
    "item_changes",
    "tasks_since",
    "use_cases_released",
    "version_approved",
]
