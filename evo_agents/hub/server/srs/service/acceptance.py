"""The results of the acceptance criteria of use cases (plan delivered-means-verified, criterion a1).

A use case in a version has the criteria its expectation holds there (``models.acceptance``, ac1 and up), each with
the digest of its words. A writer of the project, or the agent of a run as its owner, records a result of one: passed
or failed, with at least one piece of evidence (a URL, a file they put in the hub's blob store, an output of a run of
the project; 422 without) and the environment it was checked on; or clears it, which makes it unchecked again. A writer
who is no run's agent waives it with a reason. Each is a new row (``srs_acceptance_results``), never changed after.

A criterion's result is the newest row of its use case with its digest; a cleared one leaves it unchecked. So when a
later version changes a criterion's words, the criterion is unchecked again and the results of the old words are
history; a criterion that only moved keeps its result. Readers read them; nothing here touches the ledger of delivery.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.srs.models.acceptance import Criterion, criteria
from evo_agents.hub.server.srs.models.api import (
    SrsAcceptanceClearIn,
    SrsAcceptanceIn,
    SrsAcceptanceResult,
    SrsAcceptanceWaiveIn,
    SrsCriterion,
    SrsEvidence,
    SrsEvidenceIn,
    SrsUseCaseAcceptance,
)
from evo_agents.hub.server.srs.models.doc import SrsError
from evo_agents.hub.server.srs.repository import acceptance as rows
from evo_agents.hub.server.srs.repository import store
from evo_agents.hub.server.srs.repository.store import DocumentRow, Snapshot
from evo_agents.hub.server.srs.service import reviews

USE_CASE = "use_case"
PASSED, FAILED, WAIVED, CLEARED = "passed", "failed", "waived", "cleared"
UNCHECKED = "unchecked"
WEB_SCHEMES = ("http", "https")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Result:
    """A row of srs_acceptance_results, with the number of its version and the login of its recorder."""

    id: int
    item_id: int
    criterion: str
    digest: str
    words: str
    outcome: str
    evidence: list
    environment: str | None
    note: str
    version: int
    recorded_by: str
    run_id: int | None
    created_at: datetime


@dataclass(frozen=True)
class Checked:
    """A criterion of a use case in a version, its state and its result (None when unchecked)."""

    criterion: Criterion
    state: str
    result: Result | None


@dataclass(frozen=True)
class UseCaseCriteria:
    """The criteria of a use case in a version, each checked, and its results that are history, newest first."""

    key: str
    code: str | None
    title: str
    item_id: int
    checked: list[Checked]
    history: list[Result]


def judge(found: Sequence[Criterion], results: Sequence[Result]) -> tuple[list[Checked], list[Result]]:
    """Each of the criteria ``found`` with the newest of ``results`` (oldest first) of its words, and the results
    that are no criterion's now, newest first."""
    newest = {result.digest: result for result in results}
    checked, current = [], set()
    for criterion in found:
        result = newest.get(criterion.digest)
        if result is None or result.outcome == CLEARED:
            checked.append(Checked(criterion, UNCHECKED, None))
            continue
        checked.append(Checked(criterion, result.outcome, result))
        current.add(result.id)
    return checked, [result for result in reversed(results) if result.id not in current]


async def use_cases(
    conn: AsyncConnection, snap: Snapshot, indexes: Sequence[int] | None = None
) -> list[UseCaseCriteria]:
    """The criteria of the use cases of version ``snap`` (those at ``indexes`` of its items, else every one), in
    document order, each with its results."""
    items = snap.doc.items
    chosen = [at for at in (indexes if indexes is not None else range(len(items))) if items[at].kind == USE_CASE]
    ids = {items[at].key: snap.ids[items[at].key] for at in chosen if items[at].key in snap.ids}
    by_item: dict[int, list[Result]] = {}
    for row in await rows.results(conn, list(ids.values())):
        by_item.setdefault(row.item_id, []).append(Result(**row._mapping))
    found = []
    for at in chosen:
        item = items[at]
        if item.key not in ids:
            continue
        checked, history = judge(criteria(item.fields), by_item.get(ids[item.key], []))
        found.append(UseCaseCriteria(item.key, item.code, item.title, ids[item.key], checked, history))
    return found


# The API's models


def result_model(result: Result) -> SrsAcceptanceResult:
    values = {key: value for key, value in result.__dict__.items() if key != "item_id"}
    return SrsAcceptanceResult(**values | {"evidence": [SrsEvidence(**piece) for piece in result.evidence]})


def acceptance_model(slug: str, number: int, case: UseCaseCriteria) -> SrsUseCaseAcceptance:
    return SrsUseCaseAcceptance(
        document=slug,
        version=number,
        key=case.key,
        code=case.code,
        title=case.title,
        criteria=[
            SrsCriterion(
                id=one.criterion.id,
                text=one.criterion.text,
                digest=one.criterion.digest,
                state=one.state,
                result=result_model(one.result) if one.result is not None else None,
            )
            for one in case.checked
        ],
        history=[result_model(result) for result in case.history],
    )


# Reading


async def _use_case(snap: Snapshot, slug: str, ref: str) -> int:
    """The index of the use case ``ref`` names in version ``snap``; 404 for no item, 422 for an item no use case."""
    where = f"version {snap.version.number} of {slug}"
    at = snap.doc.item_index(ref, where)
    item = snap.doc.items[at]
    if item.kind != USE_CASE:
        raise SrsError(422, f"{item.code or item.title} of {where} is a {item.kind}: only a use case has criteria")
    return at


async def list_acceptance(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    slug: str,
    ref: str | None,
    version: int | None,
    sink: str | None,
) -> list[SrsUseCaseAcceptance]:
    """The criteria of every use case of a version of ``slug`` (the latest unless asked), or of use case ``ref``."""
    access = await project_access(conn, user, project)
    doc = await store.document(conn, access, slug, sink)
    snap = await store.snapshot(conn, await store.version(conn, doc, version))
    indexes = [await _use_case(snap, slug, ref)] if ref else None
    found = await use_cases(conn, snap, indexes)
    return [acceptance_model(slug, snap.version.number, case) for case in found]


async def show_acceptance(
    conn: AsyncConnection, user: Principal, project: str, slug: str, ref: str, version: int | None, sink: str | None
) -> SrsUseCaseAcceptance:
    return (await list_acceptance(conn, user, project, slug, ref, version, sink))[0]


# Writing


async def _evidence(conn: AsyncConnection, access: ProjectAccess, user_id: int, given: Sequence[SrsEvidenceIn]):
    """The pieces of evidence ``given`` as a result keeps them; 422 naming the first that is none."""
    if not given:
        raise SrsError(422, "a result of a criterion needs at least one piece of evidence: a URL, a file or an output")
    kept = []
    for piece in given:
        ref = piece.ref.strip()
        if piece.kind == "url":
            parts = urlsplit(ref)
            if parts.scheme not in WEB_SCHEMES or not parts.netloc:
                raise SrsError(422, f"evidence {ref!r} is no http or https URL")
            kept.append({"kind": "url", "ref": ref})
            continue
        if not ref.isdigit():
            raise SrsError(422, f"evidence of kind {piece.kind} names its id, a number, not {ref!r}")
        if piece.kind == "output":
            row = await rows.output(conn, access.project_id, int(ref))
            if row is None:
                raise SrsError(422, f"no run of project {access.name} has output {ref}")
            kept.append({"kind": "output", "ref": ref, "name": row.name, "sha256": row.sha256, "run_id": row.run_id})
        else:
            row = await rows.attachment(conn, user_id, int(ref))
            if row is None:
                raise SrsError(422, f"you uploaded no file {ref} to the hub")
            kept.append({"kind": "file", "ref": ref, "name": row.name, "sha256": row.sha256})
    return kept


@dataclass(frozen=True)
class Entry:
    """What a new result says: its outcome, evidence (as kept), environment and note."""

    outcome: str
    evidence: list
    environment: str | None = None
    note: str = ""


async def keep(
    conn: AsyncConnection,
    doc: DocumentRow,
    snap: Snapshot,
    at: int,
    criterion_id: str,
    entry: Entry,
    user_id: int,
    run_id: int | None,
) -> int:
    """Keep ``entry`` as the result of criterion ``criterion_id`` of the use case at ``at`` of version ``snap``, as
    member ``user_id`` (and the agent of run ``run_id``); the new row's id. 404 when the use case has no such
    criterion in that version, 422 for a passed or failed result without evidence."""
    item = snap.doc.items[at]
    found = criteria(item.fields)
    criterion = next((one for one in found if one.id == criterion_id), None)
    if criterion is None:
        held = f"ac1 to ac{len(found)}" if found else "none"
        name = item.code or item.title
        raise SrsError(404, f"{name} has no criterion {criterion_id} in version {snap.version.number} (it has {held})")
    if entry.outcome in (PASSED, FAILED) and not entry.evidence:
        raise SrsError(422, f"a {entry.outcome} result of {criterion_id} needs at least one piece of evidence")
    values = {
        "document_id": doc.id,
        "item_id": snap.ids[item.key],
        "version_id": snap.version.id,
        "criterion": criterion.id,
        "digest": criterion.digest,
        "words": criterion.text,
        "outcome": entry.outcome,
        "evidence": entry.evidence,
        "environment": entry.environment,
        "note": entry.note,
        "recorded_by": user_id,
        "run_id": run_id,
    }
    return await rows.insert_result(conn, values)


async def _write(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    target: tuple[str, str, str],
    version: int | None,
    sink: str | None,
    entry,
) -> SrsUseCaseAcceptance:
    """Keep what ``entry(access)`` makes for criterion ``target`` (slug, use case, criterion) of ``version`` (the
    latest unless asked), as a writer; the use case's criteria after."""
    slug, ref, criterion_id = target
    access = await project_access(conn, user, project)
    reviews.writer(access, "recording a result of an acceptance criterion")
    doc = await store.document(conn, access, slug, sink, lock=True)
    snap = await store.snapshot(conn, await store.version(conn, doc, version))
    at = await _use_case(snap, slug, ref)
    await keep(conn, doc, snap, at, criterion_id, await entry(access), user.user_id, user.acts_for_run)
    (case,) = await use_cases(conn, snap, [at])
    return acceptance_model(slug, snap.version.number, case)


async def record(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    target: tuple[str, str, str],
    body: SrsAcceptanceIn,
    sink: str | None,
) -> SrsUseCaseAcceptance:
    async def entry(access):
        evidence = await _evidence(conn, access, user.user_id, body.evidence)
        return Entry(body.outcome, evidence, body.environment.strip(), body.note)

    return await _write(conn, user, project, target, body.version, sink, entry)


async def clear(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    target: tuple[str, str, str],
    body: SrsAcceptanceClearIn,
    sink: str | None,
) -> SrsUseCaseAcceptance:
    async def entry(access):
        return Entry(CLEARED, [], note=body.note)

    return await _write(conn, user, project, target, body.version, sink, entry)


async def waive(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    target: tuple[str, str, str],
    body: SrsAcceptanceWaiveIn,
    sink: str | None,
) -> SrsUseCaseAcceptance:
    if user.acts_for_run is not None:
        raise SrsError(403, "the agent of a run never waives a criterion: a writer of the project does")
    if not body.reason.strip():
        raise SrsError(422, "waiving a criterion needs a reason")

    async def entry(access):
        return Entry(WAIVED, [], note=body.reason.strip())

    return await _write(conn, user, project, target, body.version, sink, entry)


# The proofs of a step (plan delivered-means-verified, criterion a4)


async def _located(conn: AsyncConnection, project_id: int, use_case: str, held: dict):
    """(document, version, index) of use case ``use_case`` (``UC ORD-1``) in the approved version of a document of
    the project, else its latest, the first document by slug that has it; None when none does. ``held`` keeps the
    versions read, by document."""
    for doc in await store.kg_documents(conn, project_id):
        if doc.id not in held:
            number = doc.approved_version or doc.latest_version
            held[doc.id] = await store.snapshot(conn, await store.version(conn, doc, number))
        snap = held[doc.id]
        try:
            at = snap.doc.item_index(use_case, doc.slug)
        except SrsError:
            continue
        if snap.doc.items[at].kind == USE_CASE:
            return doc, snap, at
    return None


async def _proof_evidence(conn: AsyncConnection, project_id: int, run_id: int, proof) -> list:
    """The evidence a proof of kind output or url is, as a result keeps it; empty for an output the run never sent."""
    if proof.get("kind") == "url":
        return [{"kind": "url", "ref": proof["locator"]}]
    output_id = proof.get("output_id")
    row = await rows.output(conn, project_id, output_id) if isinstance(output_id, int) else None
    if row is None or row.run_id != run_id:
        row = await rows.run_output(conn, project_id, run_id, proof["locator"])
    if row is None:
        return []
    return [{"kind": "output", "ref": str(row.id), "name": row.name, "sha256": row.sha256, "run_id": row.run_id}]


async def record_proofs(
    conn: AsyncConnection, project_id: int, run_id: int, recorder_id: int, found: Sequence[tuple], note: str
) -> list[str]:
    """Record as passed each criterion of a use case of ``found`` (``proofs.use_case_results``: use case, criterion,
    proof), its proof's output or URL as the evidence and its environment, as member ``recorder_id`` and the agent of
    run ``run_id``; what was not recorded and why, one line each."""
    held: dict = {}
    left = []
    for use_case, criterion_id, proof in found:
        located = await _located(conn, project_id, use_case, held)
        if located is None:
            left.append(f"{use_case} {criterion_id}: no document of the project has the use case")
            continue
        evidence = await _proof_evidence(conn, project_id, run_id, proof)
        if not evidence:
            left.append(f"{use_case} {criterion_id}: run {run_id} has no output {proof.get('locator')}")
            continue
        entry = Entry(PASSED, evidence, proof.get("environment"), note)
        try:
            await keep(conn, *located, criterion_id, entry, recorder_id, run_id)
        except SrsError as exc:
            left.append(f"{use_case} {criterion_id}: {exc.message}")
    return left


async def record_step_proofs(
    engine: AsyncEngine, project_id: int, run_id: int, recorder_id: int, found: Sequence[Sequence], note: str
) -> dict:
    """The job ``jobs.SRS_PROOFS``: ``record_proofs`` in a transaction of its own; what was not recorded is logged."""
    async with UnitOfWork(engine) as conn:
        left = await record_proofs(conn, project_id, run_id, recorder_id, [tuple(item) for item in found], note)
    for line in left:
        log.warning("use case result not recorded", extra={"run_id": run_id, "why": line})
    return {"recorded": len(found) - len(left), "left": len(left)}


__all__ = [
    "CLEARED",
    "FAILED",
    "PASSED",
    "UNCHECKED",
    "WAIVED",
    "Checked",
    "Entry",
    "Result",
    "UseCaseCriteria",
    "acceptance_model",
    "clear",
    "judge",
    "keep",
    "list_acceptance",
    "record",
    "record_proofs",
    "record_step_proofs",
    "show_acceptance",
    "use_cases",
    "waive",
]
