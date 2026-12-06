"""The tasks of an approved use case, and of an approved version, kept in step by the plugin tasks."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import feature_rule
from evo_agents.hub.plugin.calls import enabled_in
from evo_agents.hub.server.plugins.service.configs import stored_stacks
from evo_agents.hub.server.srs import BA
from evo_agents.hub.server.srs.models.diff import diff
from evo_agents.hub.server.srs.models.doc import Document, Item
from evo_agents.hub.server.srs.repository import revisions, store
from evo_agents.hub.server.srs.repository import tasks as rows
from evo_agents.hub.server.srs.repository.store import PLUGIN, DocumentRow, Snapshot
from evo_agents.hub.tables.areas.srs import PENDING_SPLIT, frame_task_key
from evo_agents.hub.tables.areas.tasks import MAX_TITLE_CHARS
from evo_agents.hub.tasks import status as task_status
from evo_agents.plugins import config as plugin_config

log = logging.getLogger(__name__)

TASKS = "tasks"
USE_CASE, BUSINESS_RULE = "use_case", "business_rule"
CANCELLED = "cancelled"
FINISHED_GROUPS = ("done", CANCELLED)
FRAME_TYPE = "story"
MAX_FRAMES = 50
APPROVED_STATES = ("approved", "superseded")
BY_USE_CASE = (
    "every use case of the version was approved on its own before it, and its tasks kept then (srs.use_case.approved)"
)


@dataclass(frozen=True)
class TasksConfig:
    prefix: str
    first: str
    cancelled: str | None
    finished: tuple[str, ...]
    type: str
    groups: tuple[tuple[str, str], ...] = ()

    def ref(self, number: int) -> str:
        return f"{self.prefix}-{number}"

    def group(self, status: str | None) -> str | None:
        return next((group for key, group in self.groups if key == status), None)


@dataclass(frozen=True)
class UseCases:
    added: list[Item]
    changed: list[Item]
    dropped: list[Item]


@dataclass
class Outcome:
    created: list[int] = field(default_factory=list)
    commented: list[int] = field(default_factory=list)
    cancelled: list[int] = field(default_factory=list)
    split_run_id: int | None = None
    no_split: str | None = None
    again: bool = False

    def as_json(self) -> dict:
        return {
            "created": self.created,
            "commented": self.commented,
            "cancelled": self.cancelled,
            "no_split": self.no_split,
        }


@dataclass(frozen=True)
class _Approval:
    doc: DocumentRow
    project_id: int
    project: str
    version: Snapshot
    previous: Snapshot | None
    approver_id: int
    approver: str
    config: TasksConfig
    release: tuple[str, int] | None = None

    @property
    def number(self) -> int:
        return self.version.version.number

    def because(self, what: str) -> str:
        if self.release is not None:
            code, rev = self.release
            return f"{what}: {self.approver} approved {code} r{rev} of {self.doc.slug} on version {self.number}"
        return f"{what} in version {self.number} of {self.doc.slug}, which {self.approver} approved"

    async def announce(self, conn: AsyncConnection, task_id: int, old: str | None, new: str) -> None:
        source = {"document": self.doc.slug, "document_id": self.doc.id, "version": self.number}
        if self.release is not None:
            source |= {"use_case": self.release[0], "rev": self.release[1]}
        groups = self.config.group(old), self.config.group(new)
        change = task_status.StatusChange(
            task_id, old, new, *groups, task_status.SRS_APPROVAL, self.config.prefix, source=source
        )
        await task_status.emit(conn, self.project_id, change)


async def tasks_config(conn: AsyncConnection, plugin, project_id: int) -> TasksConfig | None:
    stacks = await stored_stacks(conn, [plugin.id], project_id, None)
    merged = plugin_config.merge(plugin.manifest.get("config"), stacks.get(plugin.id, []))
    values = {name: item.value for name, item in merged.fields.items() if not item.secret}
    statuses = [status for status in values.get("statuses") or [] if isinstance(status, dict) and status.get("key")]
    types = [name for name in values.get("types") or [] if isinstance(name, str)]
    if not statuses or not types:
        return None
    cancelled = next((status["key"] for status in statuses if status.get("group") == CANCELLED), None)
    finished = tuple(status["key"] for status in statuses if status.get("group") in FINISHED_GROUPS)
    kind = FRAME_TYPE if FRAME_TYPE in types else types[0]
    groups = tuple((status["key"], status.get("group")) for status in statuses)
    return TasksConfig(values.get("prefix") or "T", statuses[0]["key"], cancelled, finished, kind, groups)


def _use_case_above(doc: Document, at: int) -> str | None:
    return next((doc.items[up].key for up in doc.ancestors(at) if doc.items[up].kind == USE_CASE), None)


def use_case_changes(old: Document | None, new: Document) -> UseCases:
    before = {item.key: at for at, item in enumerate(old.items)} if old is not None else {}
    now = {item.key: at for at, item in enumerate(new.items)}
    added = [item for item in new.items if item.kind == USE_CASE and item.key not in before]
    if old is None:
        return UseCases(added, [], [])
    dropped = [item for item in old.items if item.kind == USE_CASE and item.key not in now]
    touched: list[str | None] = []
    for change in diff(old, new):
        if change.kind == USE_CASE and change.change == "changed":
            touched.append(change.key)
        elif change.kind == BUSINESS_RULE:
            if change.key in now:
                touched.append(_use_case_above(new, now[change.key]))
            if change.key in before:
                touched.append(_use_case_above(old, before[change.key]))
    changed = [new.items[now[key]] for key in dict.fromkeys(touched) if key in now and key in before]
    return UseCases(added, changed, dropped)


def _frame_text(work: _Approval, item: Item, code: str) -> str:
    page = store.item_path(work.project, work.doc.slug, code)
    if work.release is not None:
        new = f"approved as r{work.release[1]} on version {work.number} by {work.approver}"
    else:
        new = f"new in version {work.number}, which {work.approver} approved"
    return (
        f'The frame task of use case {code} ("{item.title}") of the SRS document {work.doc.slug}, {new}: {page}\n\n'
        f"@{BA} splits it into child tasks, each linked to the use case; the work is done and tracked in them."
    )


async def _frame(conn: AsyncConnection, work: _Approval, item: Item, outcome: Outcome) -> None:
    project_id, code = work.project_id, item.code or item.key
    key = frame_task_key(work.doc.slug, work.number, code)
    if await rows.task_by_key(conn, project_id, key) is not None:
        return
    number = await rows.next_number(conn, project_id)
    values = {
        "project_id": project_id,
        "number": number,
        "type": work.config.type,
        "title": f"{code}: {item.title}"[:MAX_TITLE_CHARS],
        "description_md": _frame_text(work, item, code),
        "status": work.config.first,
        "label": work.doc.label,
        "external_key": key,
        "external_ref": {"source": PLUGIN, "document": work.doc.slug, "version": work.number, "use_case": code},
        "created_by": work.approver_id,
    }
    task_id = await rows.insert_task(conn, values)
    cause = work.because(f"use case {code} is new")
    await rows.history(conn, task_id, "created", None, work.config.ref(number), cause)
    link = {"task_id": task_id, "kind": "srs_item", "srs_item_id": work.version.ids[item.key]}
    await rows.insert_link(conn, {**link, "created_by": work.approver_id})
    await rows.history(conn, task_id, "link", None, f"srs_item {code}", cause)
    await work.announce(conn, task_id, None, work.config.first)
    outcome.created.append(number)


async def _open_tasks(conn: AsyncConnection, work: _Approval, item_id: int) -> list:
    return await rows.open_tasks(conn, work.project_id, item_id, work.config.finished)


async def _comment(conn: AsyncConnection, work: _Approval, task_id: int, body: str) -> None:
    values = {"task_id": task_id, "author_id": work.approver_id, "body": body}
    await rows.insert_comment(conn, values)


async def _changed(
    conn: AsyncConnection, work: _Approval, item_id: int, code: str, low: int, outcome: Outcome, what: str = "changed"
) -> None:
    compare = store.compare_path(work.project, work.doc.slug, low, work.number)
    body = (
        f"{work.because(f'Use case {code} {what}')}: see what changed since version {low} at {compare}, and "
        "check that this task still matches it."
    )
    for task in await _open_tasks(conn, work, item_id):
        await _comment(conn, work, task.id, body)
        outcome.commented.append(task.number)


async def _dropped(conn: AsyncConnection, work: _Approval, item_id: int, code: str, outcome: Outcome) -> None:
    cause = work.because(f"use case {code} was dropped")
    for task in await _open_tasks(conn, work, item_id):
        if work.config.cancelled is None:
            body = (
                f"{cause[0].upper()}{cause[1:]}. The project has no status of group cancelled: the task keeps its own."
            )
            await _comment(conn, work, task.id, body)
            outcome.commented.append(task.number)
            continue
        await rows.set_status(conn, task.id, work.config.cancelled)
        await rows.history(conn, task.id, "status", task.status, work.config.cancelled, cause)
        await work.announce(conn, task.id, task.status, work.config.cancelled)
        outcome.cancelled.append(task.number)


async def _frames_to_split(
    conn: AsyncConnection, work: _Approval, only: list[int] | None = None
) -> dict[int, tuple[str, list[str]]]:
    found: dict[int, tuple[str, list[str]]] = {}
    for row in await rows.frames(conn, work.project_id, work.doc.slug, work.config.finished, only):
        title, codes = found.setdefault(row.number, (row.title, []))
        if row.code and row.code not in codes:
            codes.append(row.code)
    return dict(list(found.items())[:MAX_FRAMES])


def split_task(
    project: str,
    slug: str,
    number: int,
    approver: str,
    frames: dict[int, tuple[str, list[str]]],
    ref: Callable[[int], str],
    release: tuple[str, int] | None = None,
) -> str:
    listed = [
        f"- {ref(n)}: {title} (use case {', '.join(codes) or 'not linked'})" for n, (title, codes) in frames.items()
    ]
    first = ref(next(iter(frames)))
    if release is not None and release[0]:
        why = (
            f"{approver} approved use case {release[0]} r{release[1]} of it on version {number}, and the hub made "
            "its frame task."
        )
        who = "who approved the use case"
    elif release is not None:
        why = (
            f"{approver} approved {release[1]} use cases of it on version {number}, and the hub made a frame task for "
            "each one new to the approved baseline."
        )
        who = "who approved the use cases"
    else:
        why = f"Version {number} of it was approved by {approver}, and the hub made a frame task for each use case new in it."
        who = "who approved the version"
    return "\n".join(
        [
            f"Split the frame tasks of the SRS document {slug} of project {project} into child tasks. {why}",
            "",
            "The open frame tasks of the document that have no child task yet:",
            *listed,
            "",
            "Follow the skill srs-tasks of your pack, for each frame task:",
            f"1. Read its use case with srs__read (document {slug}, item: the use case's code): its actor, its steps, "
            "the business rules under it and the screens it uses.",
            "2. Split it into child tasks, each one piece of work that one developer or tester finishes and checks on "
            "their own (a screen, an API, the check of a business rule, the tests of the flow): a handful, not one a "
            "step. Every business rule of the use case is in one child task.",
            "3. Create each with tasks__create: a title of its own, a description_md that says what to build and how "
            f"to check it is done (the steps and business rules it covers), parent: the frame task's number (such as "
            f"{first}), and links: the use case's code. The tool makes the task for {approver}, {who}, and "
            "refuses a child whose title another child of the same frame task has: that child exists already, so go "
            "on with the next.",
            "",
            "You create child tasks only. You change no frame task, no SRS document and no finding, you name no "
            "assignee, and you change no file of the repositories of this run.",
        ]
    )


async def _split(
    conn: AsyncConnection, work: _Approval, only: list[int] | None = None
) -> tuple[int | None, str | None]:
    # imported here: task_dispatch's imports go round a cycle when it is the first server module loaded
    from evo_agents.hub.server.runs.service.task_dispatch import hand_own_task

    frames = await _frames_to_split(conn, work, only)
    if not frames:
        return None, f"no open frame task of {work.doc.slug} waits to be split"
    task = split_task(work.project, work.doc.slug, work.number, work.approver, frames, work.config.ref, work.release)
    if work.release is not None and work.release[0]:
        title = f"@{BA} splits the tasks of {work.release[0]} r{work.release[1]} of {work.doc.slug}"
    elif work.release is not None:
        title = f"@{BA} splits the tasks of {work.release[1]} use cases of {work.doc.slug}"
    else:
        title = f"@{BA} splits the tasks of {work.doc.slug} v{work.number}"
    return await hand_own_task(conn, PLUGIN, work.project_id, BA, task, title)


async def _done_before(conn: AsyncConnection, version_id: int) -> Outcome:
    row = await rows.approval_done(conn, version_id)
    kept = row.outcome or {}
    return Outcome(
        created=list(kept.get("created") or []),
        commented=list(kept.get("commented") or []),
        cancelled=list(kept.get("cancelled") or []),
        split_run_id=row.split_run_id,
        no_split=kept.get("no_split"),
        again=True,
    )


async def approved(
    conn: AsyncConnection, document_id: int, version: int, previous: int | None, approver_id: int
) -> Outcome | None:
    project_id = await store.project_of_document(conn, document_id)
    plugin = await enabled_in(conn, TASKS, project_id) if project_id is not None else None
    doc = await store.document_by_id(conn, project_id, document_id) if plugin is not None else None
    row = await store.version(conn, doc, version) if doc is not None else None
    if row is None or row.state not in APPROVED_STATES:
        return None
    claimed = await rows.claim_approval(conn, row.id, previous, approver_id)
    if claimed is None:
        return await _done_before(conn, row.id)
    outcome = Outcome(no_split=BY_USE_CASE)
    values = {"split_run_id": outcome.split_run_id, "outcome": outcome.as_json()}
    await rows.keep_approval(conn, claimed, values)
    extra = {"document_id": document_id, "version": version, "run_id": outcome.split_run_id, "why": outcome.no_split}
    extra |= {"frames": outcome.created, "commented": outcome.commented, "cancelled": outcome.cancelled}
    log.info("srs approval kept the tasks", extra=extra)
    return outcome


async def _framed(conn: AsyncConnection, work: _Approval, item_id: int) -> bool:
    return await rows.framed(conn, work.project_id, item_id, work.config.finished, work.doc.slug)


async def _save(conn: AsyncConnection, release_id: int, outcome: Outcome) -> Outcome:
    kept = {**outcome.as_json(), "split_run_id": outcome.split_run_id}
    await rows.keep_release(conn, release_id, kept)
    return outcome


async def _batch_frames(conn: AsyncConnection, batch: list[int]) -> list[int] | None:
    found = await rows.release_tasks(conn, batch)
    if len(found) < len(set(batch)) or any(row.tasks is None for row in found):
        return None
    return [number for row in found for number in (row.tasks or {}).get("created") or []]


async def released(conn: AsyncConnection, release_id: int, batch: list[int] | None = None) -> Outcome | None:
    row = await rows.claim_release(conn, release_id)
    if row is None:
        return None
    outcome = Outcome()
    project_id = await store.project_of_document(conn, row.document_id)
    if project_id is None:
        return await _save(conn, release_id, outcome)
    plugin = await enabled_in(conn, TASKS, project_id)
    since = await feature_rule.on_since(conn, TASKS, project_id) if plugin is not None else None
    if plugin is None or row.released_by is None or (since is not None and since > row.released_at):
        outcome.no_split = f"the project did not enable the plugin {TASKS} when the use case was approved"
        return await _save(conn, release_id, outcome)
    config = await tasks_config(conn, plugin, project_id)
    if config is None:
        outcome.no_split = f"the config of plugin {TASKS} names no status or no type: no task was made"
        return await _save(conn, release_id, outcome)
    doc = await store.document_by_id(conn, project_id, row.document_id)
    number = await rows.version_number(conn, row.version_id)
    if doc is None or number is None:
        return await _save(conn, release_id, outcome)
    project, approver = await rows.names(conn, project_id, row.released_by)
    code = await rows.item_code(conn, row.item_id)
    now = await store.snapshot(conn, await store.version(conn, doc, number))
    work = _Approval(doc, project_id, project, now, None, row.released_by, approver, config, (code, row.rev))
    before = await rows.released_before(conn, row.item_id, row.rev)
    item = next((item for item in now.doc.items if item.key in now.ids and now.ids[item.key] == row.item_id), None)
    if row.change == revisions.REMOVED:
        await _dropped(conn, work, row.item_id, code, outcome)
    elif row.change == revisions.ADDED and item is not None:
        if await _framed(conn, work, row.item_id):
            await _changed(conn, work, row.item_id, code, before or number, outcome, what="was approved again")
        else:
            await _frame(conn, work, item, outcome)
    elif item is not None:
        await _changed(conn, work, row.item_id, code, before or number, outcome)
    await _save(conn, release_id, outcome)
    frames = await _batch_frames(conn, batch or [release_id])
    if frames:
        cases = len(set(batch or [release_id]))
        work = replace(work, release=work.release if cases == 1 else ("", cases))
        outcome.split_run_id, outcome.no_split = await _split(conn, work, frames)
        split = {"split_run_id": outcome.split_run_id, "no_split": outcome.no_split}
        for other in set(batch or []) - {release_id}:
            await rows.add_to_release(conn, other, split)
    elif frames is None:
        outcome.no_split = PENDING_SPLIT
    log.info(
        "srs use case release kept the tasks",
        extra={"release_id": release_id, "frames": outcome.created, "commented": outcome.commented},
    )
    return await _save(conn, release_id, outcome)


__all__ = [
    "BY_USE_CASE",
    "PENDING_SPLIT",
    "MAX_FRAMES",
    "Outcome",
    "TasksConfig",
    "UseCases",
    "approved",
    "released",
    "split_task",
    "tasks_config",
    "use_case_changes",
]
