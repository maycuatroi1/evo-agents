"""The tools of the plugin srs on the hub's /mcp, which @ba reads, proposes, comments and records findings with."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import CoreContext, enabled_in
from evo_agents.hub.server.agents.service.agent_types import enabled_type
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.service.runs import chat_run
from evo_agents.hub.server.loop.runs_of import use_case_author
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, member_principal
from evo_agents.hub.server.srs import BA
from evo_agents.hub.server.srs.models import checks, markdown
from evo_agents.hub.server.srs.models.api import SrsChange
from evo_agents.hub.server.srs.models.diff import diff as item_changes
from evo_agents.hub.server.srs.models.diff import text_of
from evo_agents.hub.server.srs.models.doc import Document, SrsError
from evo_agents.hub.server.srs.models.template import code_key
from evo_agents.hub.server.srs.repository import people, revisions, store
from evo_agents.hub.server.srs.repository.settle import proposer
from evo_agents.hub.server.srs.repository.store import compare_path
from evo_agents.hub.server.srs.repository.versions import Writer
from evo_agents.hub.server.srs.service import findings, notices, reviews, threads
from evo_agents.hub.server.srs.service.auto_review import review_entered
from evo_agents.hub.server.srs.service.convert import edit_changes
from evo_agents.hub.server.srs.service.edits import edited
from evo_agents.hub.server.srs.service.writes import give_screen_codes, write_version

log = logging.getLogger(__name__)

MAX_HITS = 50
SHOWN_PROBLEMS = 10
SHOWN_FINDINGS = 50
SHOWN_SETTLED = 20
SETTLED_CHARS = 200
CHANGES = TypeAdapter(list[SrsChange])
RACE = "another save in the project took a code or a version number at the same moment: nothing was written; try again"


def _text(text: str, *, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


@dataclass(frozen=True)
class Acting:
    access: ProjectAccess
    person: Principal
    sink: str | None
    run_id: int | None = None
    run_kind: str | None = None
    ba: bool = False
    worker: ProjectAccess | None = None

    def sees(self, doc: store.DocumentRow) -> bool:
        if self.worker is None:
            return True
        through = store.sink_of(self.worker, self.sink)
        return through is not None and self.worker.visible(doc.label, through)


async def _principal(conn: AsyncConnection, user_id: int, config) -> Principal:
    return await member_principal(conn, user_id, config)


async def _access(conn: AsyncConnection, person: Principal, project: str) -> ProjectAccess:
    try:
        return await project_access(conn, person, project)
    except HTTPException:
        raise SrsError(403, f"{person.login} holds no grant on project {project} now") from None


async def _is_ba(conn: AsyncConnection, context: CoreContext, profile_id: int | None) -> bool:
    plugin = await enabled_in(conn, context.plugin, context.project_id)
    kind = await enabled_type(conn, context.project_id, plugin.id, BA) if plugin is not None else None
    return (
        kind is not None
        and kind.disabled_at is None
        and kind.profile_deleted_at is None
        and kind.profile_id == profile_id
    )


async def acting(conn: AsyncConnection, params: dict, context: CoreContext) -> Acting:
    if context.run_id is None:
        login = (params.get("caller") or {}).get("login") or ""
        user_id = await people.user_id(conn, login)
        if user_id is None:
            raise SrsError(403, f"no member {login} on the hub")
        person = await _principal(conn, user_id, context.config)
        return Acting(await _access(conn, person, context.project), person, context.sink)
    row = await people.run(conn, context.run_id)
    person_id = row.dispatched_by
    found = await chat_run(conn, context.run_id) if row.kind == "chat" else None
    if found is not None:
        person_id = found.dispatcher_id
    person = await _principal(conn, person_id, context.config)
    access = await _access(conn, person, context.project)
    worker = None
    if person_id != row.dispatched_by:
        worker = await _access(conn, await _principal(conn, row.dispatched_by, context.config), context.project)
    ba = await _is_ba(conn, context, row.profile_id)
    return Acting(access, person, context.sink, context.run_id, row.kind, ba, worker)


async def _document(conn: AsyncConnection, who: Acting, slug: str, *, lock: bool = False) -> store.DocumentRow:
    doc = await store.document(conn, who.access, slug, who.sink, lock=lock)
    if not who.sees(doc):
        raise store.missing(who.access.name, slug)
    return doc


async def _answer(params: dict, context: CoreContext, work) -> dict:
    assert context.engine is not None
    try:
        async with UnitOfWork(context.engine) as conn:
            return _text(await work(conn, await acting(conn, params, context), params.get("arguments") or {}))
    except SrsError as exc:
        shown = [problem.message for problem in exc.problems[:SHOWN_PROBLEMS]]
        lines = [f"error: {exc.message}", *(f"- {message}" for message in shown)]
        for conflict in exc.detail or []:
            if isinstance(conflict, dict) and "latest" in conflict:
                lines.append(f"- {conflict.get('code') or conflict.get('item')} now reads:\n{conflict['latest']}")
            elif isinstance(conflict, str):
                lines.append(f"- {conflict}")
        return _text("\n".join(lines), error=True)
    except IntegrityError:
        return _text(f"error: {RACE}", error=True)


def _version_line(doc: store.DocumentRow, row: store.VersionRow) -> str:
    approved = f"version {doc.approved_version} approved last" if doc.approved_version else "no version approved yet"
    drafted = f", drafted by run #{row.drafted_by_run}" if row.drafted_by_run else ""
    return (
        f"{doc.slug} ({doc.kind}, template {doc.template}): {doc.title}\n"
        f"Version {row.number}, {row.state}, round {row.round}, by {row.author}{drafted}; {approved}."
    )


def _item_line(slug: str, number: int, item) -> str:
    return f"- {slug} v{number}: {item.code or '-'} ({item.kind}) {item.title} [key {item.key}]"


async def _documents(conn: AsyncConnection, who: Acting) -> str:
    rows = [doc for doc in await store.documents(conn, who.access, who.sink) if who.sees(doc)]
    if not rows:
        return f"Project {who.access.name} has no SRS document that {who.person.login} sees."
    lines = [f"The SRS documents of project {who.access.name}:"]
    for doc in rows:
        latest = f"latest version {doc.latest_version} ({doc.latest_state})" if doc.latest_version else "no version"
        approved = f", approved {doc.approved_version}" if doc.approved_version else ""
        lines.append(f"- {doc.slug} ({doc.kind}): {doc.title}; {latest}{approved}")
    return "\n".join(lines)


def _rev_text(known: revisions.History | None, key: str, number: int) -> str:
    revision = known.at(key, number) if known is not None else None
    if revision is None or revision.dropped:
        return ""
    held = known.baseline(key) if known is not None else None
    if held == revision.rev:
        return f" r{revision.rev} (approved)"
    sent = ", sent to review on its own" if revision.submitted_at is not None else ""
    return f" r{revision.rev} ({f'the approved baseline holds r{held}' if held else 'not approved yet'}{sent})"


def _item_text(
    doc: store.DocumentRow, row: store.VersionRow, content: Document, ref: str, known: revisions.History | None = None
) -> str:
    found = content.item_index(ref, f"version {row.number} of {doc.slug}")
    item = content.items[found]
    path = " > ".join(content.items[at].title for at in reversed(content.ancestors(found)))
    aliases = f"; also {', '.join(item.aliases)}" if item.aliases else ""
    rev = _rev_text(known, item.key or "", row.number) if item.kind == "use_case" else ""
    lines = [
        _version_line(doc, row),
        f"Item {item.code or item.key} ({item.kind}){rev}, key {item.key}{aliases}; under: {path or 'the top'}",
        "",
        text_of(item),
    ]
    under = [content.items[at] for at in content.children(found)]
    if under:
        lines += ["", "Items under it:", *(_item_line(doc.slug, row.number, child) for child in under)]
    return "\n".join(lines)


def _open_lines(slug: str, rows: list[findings.FindingRow]) -> list[str]:
    if not rows:
        return []
    lines = [f"Open findings of {slug} ({len(rows)}):"]
    for row in rows[:SHOWN_FINDINGS]:
        about = f", {row.item_code or row.item}" if row.item else ""
        sources = "; ".join(str(findings.Source(**source)) for source in row.sources)
        lines.append(f"- #{row.id} {row.level} {row.kind}, on version {row.version}{about}: {row.summary} [{sources}]")
        if row.options:
            lines.append(
                "  Choices: " + "; ".join(f"{findings.OPTION_KEYS[at]}. {text}" for at, text in enumerate(row.options))
            )
    if len(rows) > SHOWN_FINDINGS:
        lines.append("- also open: " + ", ".join(f"#{row.id}" for row in rows[SHOWN_FINDINGS:]))
    return lines


def _settled_lines(slug: str, rows: list[findings.FindingRow]) -> list[str]:
    chosen = [row for row in rows if row.level == findings.DECIDE and row.settled_by]
    if not chosen:
        return []
    chosen.sort(key=lambda row: row.settled_at or row.created_at, reverse=True)
    lines = [f"Choices members settled on findings of {slug}, newest first ({len(chosen)}):"]
    for row in chosen[:SHOWN_SETTLED]:
        about = f" {row.item_code or row.item}" if row.item else ""
        when = f" on {row.settled_at:%Y-%m-%d}" if row.settled_at else ""
        resolution = " ".join((row.resolution or "").split())
        if len(resolution) > SETTLED_CHARS:
            resolution = resolution[:SETTLED_CHARS].rsplit(" ", 1)[0] + " ..."
        lines.append(f"- #{row.id}{about}, by {row.settled_by}{when}: {resolution}")
    return lines


def _threads_lines(found: list[threads.Thread], content: Document) -> list[str]:
    lines = []
    for thread in found:
        root = thread.root
        state = threads.anchor(content, root.item, root.quote)
        passage = (
            f' on "{root.quote[:80]}"' + (" (passage changed)" if state == threads.CHANGED else "")
            if root.quote
            else ""
        )
        lines.append(
            f"- thread {root.id} by {root.author}{passage}, {len(thread.replies)} answer(s): {root.body[:120]}"
        )
    return ["", "Open threads (srs__read with thread to read one):", *lines] if lines else []


async def _thread(conn: AsyncConnection, doc: store.DocumentRow, row: store.VersionRow, content: Document, ref: int):
    found = threads.threads(await reviews.comments(conn, doc))
    thread = next((one for one in found if ref in {one.root.id, *(reply.id for reply in one.replies)}), None)
    if thread is None:
        raise SrsError(404, f"document {doc.slug} has no comment {ref}")
    state = threads.anchor(content, thread.root.item, thread.root.quote)
    return threads.thread_text(doc.slug, thread, state, row.number)


async def _read(conn: AsyncConnection, who: Acting, args: dict) -> str:
    if not args.get("document"):
        return await _documents(conn, who)
    doc = await _document(conn, who, args["document"])
    row = await store.version(conn, doc, args.get("version"))
    snap = await store.snapshot(conn, row)
    if args.get("thread"):
        return await _thread(conn, doc, row, snap.doc, int(args["thread"]))
    if args.get("item"):
        text = _item_text(doc, row, snap.doc, args["item"], await revisions.history(conn, doc.id))
        key = snap.doc.items[snap.doc.item_index(args["item"], f"version {row.number} of {doc.slug}")].key or ""
        found = threads.chosen(threads.threads(await reviews.comments(conn, doc)), threads.under(snap.doc, key), "open")
        return "\n".join([text, *_threads_lines(found, snap.doc)])
    problems = checks.problems(snap.doc, (await store.settings(conn, who.access)).template)
    lines = [_version_line(doc, row)]
    if problems:
        lines.append(f"Problems ({len(problems)}):")
        lines += [f"- {p.level}: {p.message}" for p in problems[:SHOWN_PROBLEMS]]
    lines += _open_lines(doc.slug, await findings.findings(conn, doc, findings.OPEN))
    lines += _settled_lines(doc.slug, await findings.findings(conn, doc, findings.RESOLVED))
    lines += ["", markdown.render(snap.doc)]
    return "\n".join(lines)


async def read(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, _read)


async def _search(conn: AsyncConnection, who: Acting, args: dict) -> str:
    query = args["query"].strip()
    wanted, words, kinds = code_key(query), query.lower(), set(args.get("kinds") or ())
    hits = []
    for doc in await store.documents(conn, who.access, who.sink):
        if not doc.latest_version or not who.sees(doc) or args.get("document") not in (None, doc.slug):
            continue
        row = await store.version(conn, doc)
        for item in (await store.snapshot(conn, row)).doc.items:
            if kinds and item.kind not in kinds:
                continue
            by_code = wanted in {code_key(code) for code in item.codes()}
            if by_code or words in item.title.lower() or words in item.body.lower():
                hits.append((not by_code, _item_line(doc.slug, row.number, item)))
    if not hits:
        return f"No item of the latest versions matches {query!r}."
    hits.sort(key=lambda hit: hit[0])
    shown = [line for _, line in hits[:MAX_HITS]]
    more = f" (the first {MAX_HITS} of {len(hits)})" if len(hits) > MAX_HITS else ""
    return "\n".join([f"Items that match {query!r}{more}, codes first:", *shown])


async def search(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, _search)


def _changes_text(slug: str, low: int, high: int, old: Document, new: Document) -> str:
    changes = item_changes(old, new)
    lines = [f"{slug}: version {low} to version {high}, {len(changes)} item(s) changed."]
    for change in changes:
        title = change.title_to or change.title_from or ""
        lines += ["", f"## {change.change}: {change.code or change.key} ({change.kind}) {title}", *change.lines]
    return "\n".join(lines)


async def _diff(conn: AsyncConnection, who: Acting, args: dict) -> str:
    doc = await _document(conn, who, args["document"])
    old = await store.snapshot(conn, await store.version(conn, doc, args["from"]))
    new = await store.snapshot(conn, await store.version(conn, doc, args["to"]))
    return _changes_text(doc.slug, args["from"], args["to"], old.doc, new.doc)


async def diff(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, _diff)


def _ba_run(who: Acting, tool: str, kinds: tuple[str, ...]) -> None:
    if who.run_id is None or not who.ba or who.run_kind not in kinds:
        runs = " or ".join(f"a {kind} run" for kind in kinds)
        raise SrsError(403, f"only the agent of {runs} of @{BA} in project {who.access.name} calls srs__{tool}")


async def _loop_author(conn: AsyncConnection, who: Acting) -> int | None:
    if who.run_kind != "task":
        return None
    author_id = await use_case_author(conn, who.run_id)
    if author_id is None:
        raise SrsError(
            403,
            f"only the agent of a chat run of @{BA}, or of a task run of @{BA} the Loop of project {who.access.name} "
            "handed out for a use case, calls srs__propose",
        )
    return author_id


async def _author(conn: AsyncConnection, who: Acting, doc: store.DocumentRow) -> tuple[Principal, ProjectAccess]:
    author_id = await _loop_author(conn, who) or await proposer(conn, who.run_id, doc.id)
    if author_id is None or author_id == who.person.user_id:
        return who.person, who.access
    author = await _principal(conn, author_id, None)
    return author, await _access(conn, author, who.access.name)


async def _propose(conn: AsyncConnection, who: Acting, args: dict) -> str:
    if who.ba and who.run_kind == "task":
        await _loop_author(conn, who)
    else:
        _ba_run(who, "propose", ("chat",))
    try:
        changes = edit_changes(CHANGES.validate_python(args["changes"]))
    except ValidationError as exc:
        raise SrsError(422, f"the changes are not taken: {exc.errors()[0]['msg']}") from None
    slug = args["document"]
    doc = await _document(conn, who, slug, lock=True)
    author, access = await _author(conn, who, doc)
    reviews.writer(access, f"proposing a version as {author.login}")
    latest = await store.snapshot(conn, await store.version(conn, doc))
    number = args["base_version"]
    base = (
        latest
        if number == latest.version.number
        else await store.snapshot(conn, await store.version(conn, doc, number))
    )
    content = edited(latest, base, changes)
    await give_screen_codes(conn, access.project_id, content)
    settings = await store.settings(conn, access)
    writer = Writer(access.project_id, doc.id, author.user_id, False, who.run_id)
    made = await write_version(conn, writer, content, latest, settings.template, args["summary"], number)
    doc = await store.document(conn, access, slug, who.sink)
    sent = await reviews.submit(conn, access, doc, made, settings)
    review = await review_entered(conn, access, doc, sent)
    if review is None or not settings.wait_for_ba:
        await notices.tell_reviewers(conn, access.project_id, doc, sent)
    new = await store.snapshot(conn, sent)
    since = latest.version.number
    login = author.login
    head = f"Version {made} of {slug} is in review, drafted by run #{who.run_id} and written as {login}"
    if settings.self_approval:
        approver = f"{head}. Self-approval is on in project {access.name}, so {login} may approve it as any writer may."
    else:
        approver = f"{head}, who therefore does not approve it: another member of the project does."
    said = [approver, f"Compare it with version {since}: {compare_path(access.name, slug, since, made)}"]
    if review is not None:
        said.append(
            f"@{BA} reviews it in run #{review}; its comments are advice and block no approval, and an open finding "
            "of level decide it records holds approval until members settle it."
        )
    return "\n".join([*said, "", _changes_text(slug, since, made, latest.doc, new.doc)])


async def propose(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, _propose)


async def _comment(conn: AsyncConnection, who: Acting, args: dict) -> str:
    _ba_run(who, "comment", ("chat", "task"))
    doc = await _document(conn, who, args["document"], lock=True)
    asked = reviews.CommentRequest(args["body"], args.get("version"), args.get("item"), args.get("parent_id"))
    row = await reviews.comment(conn, who.access, who.person, doc, asked, run_id=who.run_id)
    if row.parent_id is not None:
        thread = next(one for one in threads.threads(await reviews.comments(conn, doc)) if one.root.id == row.parent_id)
        await threads.told(conn, who.access, doc, thread, row)
    where = f"item {row.item_code or row.item}" if row.item else f"version {row.version}" if row.version else "it"
    return f"Comment {row.id} on {where} of {doc.slug}, as {who.person.login}, drafted by run #{who.run_id}."


async def comment(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, _comment)


async def _settler(conn: AsyncConnection, who: Acting, login: str | None) -> int | None:
    if login is None:
        return None
    user_id = await people.user_id(conn, login)
    if user_id is None:
        raise SrsError(422, f"no member {login} on the hub settled the finding")
    access = await _access(conn, await _principal(conn, user_id, None), who.access.name)
    if access.role is None:
        raise SrsError(422, f"{login} holds no grant on project {who.access.name}")
    return user_id


def _finding_text(row: findings.FindingRow, slug: str, done: str) -> str:
    about = f"item {row.item_code or row.item}" if row.item else "the whole document"
    lines = [
        f"Finding {row.id} of {slug} {done}: {row.level}, {row.kind}, on version {row.version}, about {about}.",
        f"Summary: {row.summary}",
        "Sources: " + "; ".join(str(findings.Source(**source)) for source in row.sources),
    ]
    if row.options:
        lines.append(
            "Choices: " + "; ".join(f"{findings.OPTION_KEYS[at]}. {text}" for at, text in enumerate(row.options))
        )
    if row.status != findings.OPEN:
        by = f" by {row.settled_by}" if row.settled_by else " from the graph" if row.status == findings.RESOLVED else ""
        lines.append(f"{row.status.capitalize()}{by}: {row.resolution}")
        if row.resolution_sources:
            lines.append("Settled by: " + "; ".join(str(findings.Source(**s)) for s in row.resolution_sources))
    elif row.level == findings.DECIDE:
        held = "the use case it is about is not approved" if row.item else "no use case of the document is approved"
        lines.append(f"While it is open, no version of the document is approved, and {held}.")
    if row.chat_link:
        lines.append(f"Chat: {row.chat_link}")
    return "\n".join(lines)


async def _finding(conn: AsyncConnection, who: Acting, args: dict, graph_refs) -> str:
    _ba_run(who, "finding", ("chat", "task"))
    action = args["action"]
    findings.checked_args(action, args)
    settling = action == "resolve"
    sources = findings.sources_of(args.get("sources"), settling=settling)
    link = findings.chat_link(args.get("chat_link"))
    problems, authors = await findings.looked_up(who.access.name, sources, graph_refs)
    if problems:
        raise findings.refused(problems)
    doc = await _document(conn, who, args["document"], lock=True)
    if action == "record":
        new = findings.NewFinding(
            args["kind"],
            args["level"],
            args["summary"],
            sources,
            args.get("version"),
            args.get("item"),
            tuple(args.get("options") or ()),
        )
        row = await findings.record(conn, who.access, doc, new, who.run_id, authors)
        return _finding_text(row, doc.slug, "is recorded")
    if action == "reopen":
        return _finding_text(await findings.reopen(conn, doc, args["finding"]), doc.slug, "is open again")
    status = findings.RESOLVED if settling else findings.WAIVED
    settler = await _settler(conn, who, args.get("settled_by"))
    how = findings.Settling(status, args["resolution"], settler, sources, link)
    row = await findings.settle(conn, who.access, doc, args["finding"], how)
    if row.level == findings.DECIDE:
        await notices.findings_settled(conn, who.access.project_id, doc)
    return _finding_text(row, doc.slug, f"is {status}")


async def finding(params: dict, context: CoreContext) -> dict:
    return await _answer(params, context, lambda conn, who, args: _finding(conn, who, args, context.graph_refs))


__all__ = ["Acting", "acting", "comment", "compare_path", "diff", "finding", "propose", "read", "search"]
